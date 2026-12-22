"""Reprocess service — reprocesses existing raw entries to update structured data."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.domain.schemas import (
    AuditLogCreate,
    ExtractionResult,
    StructuredEntryRevision,
)
from personal_intelligence_engine.app.domain.taxonomy import entry_areas, entry_tags, entry_types
from personal_intelligence_engine.app.domain.types import (
    LOW_CONFIDENCE_THRESHOLD,
    AuditAction,
    AuditStatus,
    EntryType,
)
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.repositories.entries_repository import EntriesRepository
from personal_intelligence_engine.app.repositories.revisions_repository import RevisionsRepository
from personal_intelligence_engine.app.services import curation
from personal_intelligence_engine.app.services.audit_service import AuditService
from personal_intelligence_engine.app.services.extraction_service import ExtractionService, Extractor
from personal_intelligence_engine.app.services.markdown_service import MarkdownService


class ReprocessService:
    """Orchestrates safe reprocessing of stored personal knowledge entries."""

    def __init__(
        self,
        config: Config,
        db: Database,
        entries_repo: EntriesRepository,
        revisions_repo: RevisionsRepository,
        extraction: ExtractionService,
        audit: AuditService,
        markdown_service: MarkdownService,
        extractor: Extractor,
    ) -> None:
        self.config = config
        self.db = db
        self.entries_repo = entries_repo
        self.revisions_repo = revisions_repo
        self.extraction = extraction
        self.audit = audit
        self.markdown_service = markdown_service
        self.extractor = extractor

    def reprocess_entry(self, structured_entry_id: str, dry_run: bool = True) -> dict[str, Any]:
        """Reprocess a single structured entry by re-running extraction and validation.

        Args:
            structured_entry_id: The ID of the structured entry to reprocess.
            dry_run: If True, do not apply changes or write to database/logs.

        Returns:
            A dict containing comparison information, IDs, and change status.
        """
        structured = self.entries_repo.get_entry_detail(structured_entry_id)
        if not structured:
            raise ValueError(f"No entry found for structured entry ID '{structured_entry_id}'.")

        raw_entry_id = structured["raw_entry_id"]
        raw_content = structured["raw_content"]

        # Determine old tags
        old_tags = entry_tags(structured.get("structured_json"))
        old_types = entry_types(structured["entry_type"], structured.get("structured_json"))
        old_areas = entry_areas(structured.get("structured_json"))

        # Re-run extraction, then keep what humans decided (overrides, edits, review)
        extraction, preserved = self._preserve_curation(
            structured, self.extraction.extract(raw_content), old_tags
        )

        # Validate result; a human approval/rejection is never recomputed
        human_review = self._has_human_review(raw_entry_id)
        validation_status = "valid"
        if extraction.confidence < LOW_CONFIDENCE_THRESHOLD:
            validation_status = "needs_review"
        if human_review and validation_status != structured["validation_status"]:
            validation_status = structured["validation_status"]
            preserved["validation_status"] = curation.HUMAN_REVIEW

        new_payload_str = extraction.to_structured_json()
        new_tags = extraction.tags

        comparison = {
            "entry_type": {"before": structured["entry_type"], "after": extraction.entry_type.value},
            "project": {"before": structured["project"], "after": extraction.project},
            "summary": {"before": structured["summary"], "after": extraction.summary},
            "confidence": {"before": structured["confidence"], "after": extraction.confidence},
            "validation_status": {"before": structured["validation_status"], "after": validation_status},
            "types": {"before": old_types, "after": [t.value for t in extraction.types]},
            "areas": {"before": old_areas, "after": extraction.areas},
            "tags": {"before": old_tags, "after": new_tags},
        }

        has_changes = False
        for val in comparison.values():
            if val["before"] != val["after"]:
                has_changes = True

        if dry_run:
            return {
                "structured_entry_id": structured_entry_id,
                "raw_entry_id": raw_entry_id,
                "comparison": comparison,
                "has_changes": has_changes,
                "preserved": preserved,
                "dry_run": True,
            }

        # Apply changes
        before_dict = {
            "id": structured["structured_entry_id"],
            "raw_entry_id": raw_entry_id,
            "entry_type": structured["entry_type"],
            "project": structured["project"],
            "summary": structured["summary"],
            "confidence": structured["confidence"],
            "structured_json": structured["structured_json"],
            "validation_status": structured["validation_status"],
            "created_at": structured["created_at"],
            "updated_at": structured.get("updated_at") or structured["created_at"],
        }

        updated_at = datetime.now(UTC).isoformat()

        after_dict = {
            "id": structured["structured_entry_id"],
            "raw_entry_id": raw_entry_id,
            "entry_type": extraction.entry_type.value,
            "project": extraction.project,
            "summary": extraction.summary,
            "confidence": extraction.confidence,
            "structured_json": new_payload_str,
            "validation_status": validation_status,
            "created_at": structured["created_at"],
            "updated_at": updated_at,
        }

        # Identify changed fields
        changed_fields = []
        for key in ["entry_type", "project", "summary", "confidence", "structured_json", "validation_status"]:
            if before_dict[key] != after_dict[key]:
                changed_fields.append(key)

        with self.db.transaction():
            # Create revision record
            revision = StructuredEntryRevision(
                id=str(uuid.uuid4()),
                structured_entry_id=structured_entry_id,
                raw_entry_id=raw_entry_id,
                before_json=json.dumps(before_dict, ensure_ascii=False),
                after_json=json.dumps(after_dict, ensure_ascii=False),
                changed_fields_json=json.dumps(changed_fields, ensure_ascii=False),
                reason="reprocess",
                actor="system",
            )
            self.revisions_repo.create_revision(revision)

            # Update structured entry in DB
            self.entries_repo.update_structured_entry(
                structured_entry_id=structured_entry_id,
                entry_type=extraction.entry_type.value,
                project=extraction.project,
                summary=extraction.summary,
                confidence=extraction.confidence,
                structured_json=new_payload_str,
                validation_status=validation_status,
                updated_at=updated_at,
            )

            # Update raw entry status
            raw_status = "processed"
            if extraction.confidence < LOW_CONFIDENCE_THRESHOLD and not human_review:
                raw_status = "needs_review"
            self.entries_repo.update_raw_entry_status(raw_entry_id, raw_status, updated_at)

            # Log audit logs
            method_name = self._extractor_method()
            model_name = self._extractor_model_name()
            prompt_version = self._extractor_prompt_version()

            self.audit.log(AuditLogCreate(
                raw_entry_id=raw_entry_id,
                action=AuditAction.EXTRACTION_COMPLETED,
                actor="system",
                method=f"reprocess:{method_name}",
                model_name=model_name,
                prompt_version=prompt_version,
                status=AuditStatus.SUCCESS,
            ))

            self.audit.log(AuditLogCreate(
                raw_entry_id=raw_entry_id,
                action=AuditAction.VALIDATION_COMPLETED,
                actor="system",
                method="reprocess",
                status=AuditStatus.SUCCESS,
            ))

            if extraction.confidence < LOW_CONFIDENCE_THRESHOLD:
                self.audit.log(AuditLogCreate(
                    raw_entry_id=raw_entry_id,
                    action=AuditAction.LOW_CONFIDENCE,
                    actor="system",
                    status=AuditStatus.WARNING,
                    error_message=(
                        f"Confidence {extraction.confidence:.2f} below "
                        f"threshold {LOW_CONFIDENCE_THRESHOLD}"
                    ),
                ))

        updated_structured_entry = self.entries_repo.get_structured_entry(structured_entry_id)
        if updated_structured_entry is None:
            raise RuntimeError(
                f"Reprocessed structured entry '{structured_entry_id}' could not be reloaded."
            )
        projection = self.markdown_service.refresh_note(updated_structured_entry, raw_content)

        return {
            "structured_entry_id": structured_entry_id,
            "raw_entry_id": raw_entry_id,
            "comparison": comparison,
            "has_changes": has_changes,
            "preserved": preserved,
            "dry_run": False,
            **projection,
        }

    def _preserve_curation(
        self,
        structured: dict[str, Any],
        extraction: ExtractionResult,
        old_tags: list[str],
    ) -> tuple[ExtractionResult, dict[str, str]]:
        """Reapply add-time overrides and keep human-edited fields; report what was kept and why."""
        extracted = extraction
        preserved: dict[str, str] = {}
        overrides = curation.decode_overrides(structured.get("raw_metadata_json"))

        if overrides is None:
            # Created before overrides were stored: the current project, type and tags
            # may have come from the user, so keep them (conservative).
            updates: dict[str, Any] = {}
            if structured["project"] is not None:
                updates["project"] = structured["project"]
            updates["entry_type"] = EntryType(structured["entry_type"])
            updates["tags"] = curation.merge_tags(list(old_tags), list(extraction.tags))
            extraction = extraction.model_copy(update=updates)
            reason = curation.LEGACY_ENTRY
        else:
            extraction = curation.apply_overrides(extraction, **overrides)
            reason = curation.ADD_OVERRIDE

        for field in ("project", "entry_type", "areas", "tags"):
            if getattr(extraction, field) != getattr(extracted, field):
                preserved[field] = reason

        human_fields = self._human_edited_fields(structured["structured_entry_id"])
        types = [EntryType(t) for t in entry_types(structured["entry_type"], structured.get("structured_json"))]
        current = {
            "project": structured["project"],
            "summary": structured["summary"],
            "areas": entry_areas(structured.get("structured_json")),
            "tags": list(old_tags),
        }
        updates = {}
        if {"entry_type", "types"} & set(human_fields) and extraction.types != types:
            # Editing any type means the user chose the whole list.
            updates["entry_type"], updates["secondary_types"] = types[0], types[1:]
            preserved["entry_type"] = curation.HUMAN_EDIT
        for field, value in current.items():
            if field in human_fields and getattr(extraction, field) != value:
                updates[field] = value
                preserved[field] = curation.HUMAN_EDIT
        if updates:
            extraction = extraction.model_copy(update=updates)
        return extraction, preserved

    def _human_edited_fields(self, structured_entry_id: str) -> list[str]:
        fields: list[str] = []
        for revision in self.revisions_repo.list_revisions_for_structured_entry(structured_entry_id):
            if revision.actor != "user":
                continue
            for field in json.loads(revision.changed_fields_json):
                if field in curation.HUMAN_EDITABLE_FIELDS and field not in fields:
                    fields.append(field)
        return fields

    def _has_human_review(self, raw_entry_id: str) -> bool:
        decisions = {AuditAction.REVIEW_APPROVED, AuditAction.REVIEW_REJECTED}
        return any(log.action in decisions for log in self.audit.get_logs_for_entry(raw_entry_id))

    def _extractor_method(self) -> str:
        if self.config.extractor_backend == "ollama":
            return "ollama"
        return "fake_extractor"

    def _extractor_model_name(self) -> str:
        if self.config.extractor_backend == "ollama":
            return self.config.ollama_model
        return "FakeExtractor"

    def _extractor_prompt_version(self) -> str | None:
        prompt_version = getattr(self.extractor, "prompt_version", None)
        if isinstance(prompt_version, str) and prompt_version:
            return prompt_version
        return None
