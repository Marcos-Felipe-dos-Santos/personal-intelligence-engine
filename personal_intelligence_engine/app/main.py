"""Main application orchestrator for PIE.

Wires together config, database, repositories, services, and adapters.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from personal_intelligence_engine.app.adapters.categorizer import CategorizationContext
from personal_intelligence_engine.app.adapters.extractor_factory import build_backend, build_extractor
from personal_intelligence_engine.app.adapters.markdown_writer import MarkdownWriter
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.domain.errors import ExtractorError
from personal_intelligence_engine.app.domain.schemas import (
    AuditLogCreate,
    RawEntry,
    StructuredEntry,
    StructuredEntryRevision,
)
from personal_intelligence_engine.app.domain.taxonomy import (
    MAX_AREAS,
    MAX_TYPES,
    entry_areas,
    entry_doubts,
    entry_tags,
    entry_types,
    payload_of,
)
from personal_intelligence_engine.app.domain.types import (
    LOW_CONFIDENCE_THRESHOLD,
    AuditAction,
    AuditStatus,
    EntryStatus,
    EntryType,
    ValidationStatus,
)
from personal_intelligence_engine.app.repositories.audit_repository import AuditRepository
from personal_intelligence_engine.app.repositories.captures_repository import CapturesRepository
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.repositories.entries_repository import EntriesRepository
from personal_intelligence_engine.app.repositories.reports_repository import ReportsRepository
from personal_intelligence_engine.app.repositories.revisions_repository import RevisionsRepository
from personal_intelligence_engine.app.services.areas_service import AreasService
from personal_intelligence_engine.app.services.audit_service import AuditService
from personal_intelligence_engine.app.services.backup_export_service import BackupExportService
from personal_intelligence_engine.app.services.capture_service import CaptureService
from personal_intelligence_engine.app.services.curation import (
    apply_overrides,
    decode_overrides,
    encode_overrides,
    is_private,
    merge_tags,
)
from personal_intelligence_engine.app.services.extraction_service import ExtractionService
from personal_intelligence_engine.app.services.ingestion_service import IngestionService
from personal_intelligence_engine.app.services.markdown_service import MarkdownService
from personal_intelligence_engine.app.services.queue_service import QueueService
from personal_intelligence_engine.app.services.report_service import ReportService
from personal_intelligence_engine.app.services.reprocess_service import ReprocessService
from personal_intelligence_engine.app.services.validation_service import ValidationService

if TYPE_CHECKING:
    # Optional adapter: imported only when the ollama backend is selected.
    from personal_intelligence_engine.app.adapters.local_llm_extractor import OllamaClient


class AlreadyStructuredError(ValueError):
    """The raw entry already has a structured entry, so there is nothing left to categorize."""


class PIEApp:
    """Top-level application — facade for the full pipeline."""

    def __init__(self, config: Config | None = None) -> None:
        self.config = config or Config()
        self.config.ensure_dirs()

        # Database
        self.db = Database(self.config)
        self.db.run_migrations()

        # Repositories
        self.entries_repo = EntriesRepository(self.db)
        self.audit_repo = AuditRepository(self.db)
        self.reports_repo = ReportsRepository(self.db)
        self.revisions_repo = RevisionsRepository(self.db)

        # Adapters
        self.areas = AreasService(self.db)
        self.extractor = build_extractor(self.config, self._categorization_context)
        self.markdown_writer = MarkdownWriter(self.config.notes_dir)

        # Services
        self.ingestion = IngestionService(self.entries_repo)
        self.extraction = ExtractionService(self.extractor, self.areas)
        self.validation = ValidationService(self.entries_repo)
        self.markdown = MarkdownService(self.markdown_writer, self.entries_repo)
        self.audit = AuditService(self.audit_repo)
        self.captures_repo = CapturesRepository(self.db)
        self.captures = CaptureService(self.db, self.ingestion, self.audit, self.captures_repo)
        self.queue = QueueService(
            self.db,
            self.captures_repo,
            categorize=self._categorize_captured,
            give_up=self._record_extraction_failure,
            summarize_error=self._summarize_error,
        )
        self.report = ReportService(
            self.entries_repo,
            self.reports_repo,
            self.config.reports_dir,
            self.config.local_timezone,
        )
        self.backup_export = BackupExportService(self.config, self.db)
        self.reprocess = ReprocessService(
            self.config,
            self.db,
            self.entries_repo,
            self.revisions_repo,
            self.extraction,
            self.audit,
            self.markdown,
        )

    def _categorization_context(self) -> CategorizationContext:
        """What an AI backend may choose from. Project names of private entries are left out."""
        return CategorizationContext(
            areas=self.areas.list(),
            projects=self.entries_repo.known_projects(),
            today=datetime.now(ZoneInfo(self.config.local_timezone)).date(),
        )

    def add_entry(
        self,
        text: str,
        source: str = "cli",
        *,
        project: str | None = None,
        entry_type: str | None = None,
        types: list[str] | None = None,
        areas: list[str] | None = None,
        tags: list[str] | None = None,
        auto_approve: bool = False,
    ) -> dict:
        """Full pipeline: ingest → extract → override → validate → markdown → audit.

        Args:
            text: Raw text content.
            source: Source identifier (default: "cli").
            project: Optional project name override.
            entry_type: Optional entry type override (must be a valid EntryType value).
            types: Optional list of types, main one first; replaces entry_type.
            areas: Optional list of life areas (ids or names from 'pie areas list').
            tags: Optional list of tags to merge with extracted tags.
            auto_approve: If True, skip needs_review even for low-confidence entries.

        Returns:
            Dict with entry_id, structured_entry_id, status, note_path.
        """
        chosen_types = _check_types(types if types is not None else [entry_type] if entry_type else [])
        chosen_areas = _check_areas(self.areas.require(areas or []))

        # Committed before extraction, so the raw input survives a failing extractor.
        raw = self.captures.save(
            text, source, encode_overrides(project, chosen_types, tags, chosen_areas), method="cli"
        )
        return self._process_raw_entry(
            raw, project=project, types=chosen_types, areas=chosen_areas, tags=tags, auto_approve=auto_approve
        )

    def retry_raw_entry(self, raw_entry_id: str) -> dict:
        """Retry an unstructured pending/error entry without creating or editing raw text."""
        raw = self.entries_repo.get_retry_candidate(raw_entry_id)
        if raw is None:
            raise ValueError(f"No recoverable raw entry found for ID '{raw_entry_id}'.")
        overrides = decode_overrides(raw.metadata_json) or {}
        return self.queue.run_now(raw.id, lambda: self._process_raw_entry(raw, **overrides))

    def _categorize_captured(self, raw: RawEntry) -> dict:
        """Structure a queued entry; if someone already did, return that entry."""
        try:
            return self._process_raw_entry(raw, **(decode_overrides(raw.metadata_json) or {}), record_failure=False)
        except AlreadyStructuredError:
            structured = self.entries_repo.get_structured_entry_by_raw_id(raw.id)
            assert structured is not None
            return self._entry_result(structured)

    def _ensure_not_structured(self, raw: RawEntry) -> None:
        if self.entries_repo.get_structured_entry_by_raw_id(raw.id) is not None:
            raise AlreadyStructuredError(f"Entry '{raw.id}' was already categorized.")

    def entry_for_raw(self, raw_entry_id: str) -> dict | None:
        """The categorized entry of a captured message, or None while there is none."""
        structured = self.entries_repo.get_structured_entry_by_raw_id(raw_entry_id)
        if structured is None:
            return None
        raw = self.db.fetchone("SELECT metadata_json, deleted_at FROM raw_entries WHERE id = ?;", (raw_entry_id,))
        assert raw is not None
        return {
            **self._entry_result(structured),
            "private": is_private(raw["metadata_json"]),
            "deleted": raw["deleted_at"] is not None,
        }

    def _record_extraction_failure(self, raw: RawEntry, exc: Exception) -> None:
        with self.db.transaction():
            self.entries_repo.update_raw_entry_status(
                raw.id,
                EntryStatus.ERROR.value,
                datetime.now(UTC).isoformat(),
            )
            self.audit.log(
                AuditLogCreate(
                    raw_entry_id=raw.id,
                    action=AuditAction.EXTRACTION_COMPLETED,
                    actor="system",
                    **self.extraction.provenance().model_dump(),
                    status=AuditStatus.ERROR,
                    error_message=self._summarize_error(exc, raw_text=raw.content),
                )
            )

    def _entry_result(self, structured: StructuredEntry) -> dict:
        return {
            "entry_id": structured.raw_entry_id,
            "structured_entry_id": structured.id,
            "entry_type": structured.entry_type.value,
            "types": entry_types(structured.entry_type, structured.structured_json),
            "areas": entry_areas(structured.structured_json),
            "project": structured.project,
            "summary": structured.summary,
            "confidence": structured.confidence,
            "validation_status": structured.validation_status.value,
            "doubts": entry_doubts(structured.structured_json),
            "note_path": str(self.config.notes_dir / f"{structured.id}.md"),
            "status": "ok",
        }

    def _process_raw_entry(
        self,
        raw: RawEntry,
        *,
        project: str | None = None,
        types: list[str] | None = None,
        areas: list[str] | None = None,
        tags: list[str] | None = None,
        auto_approve: bool = False,
        record_failure: bool = True,
    ) -> dict:
        """Structure a preserved raw entry; pending entries can also be retried after a rollback."""
        text = raw.content
        self._ensure_not_structured(raw)  # cheap check, before paying for the extraction
        # 2. Extract structured data
        try:
            extraction = self.extraction.extract(text, private=is_private(raw.metadata_json))
        except Exception as exc:
            if record_failure:
                self._record_extraction_failure(raw, exc)
            raise

        # 2b. Apply user-provided overrides
        extraction = apply_overrides(
            extraction,
            project=project,
            types=types,
            areas=areas,
            tags=tags,
        )

        answered_by = extraction.provenance or self.extraction.provenance()

        structured = None
        try:
            with self.db.transaction():
                # Again under the write lock: another worker may have finished meanwhile.
                self._ensure_not_structured(raw)
                # Audit: extraction completed
                self.audit.log(
                    AuditLogCreate(
                        raw_entry_id=raw.id,
                        action=AuditAction.EXTRACTION_COMPLETED,
                        actor="system",
                        **answered_by.model_dump(),
                        status=AuditStatus.SUCCESS,
                    )
                )

                # 3. Validate and save structured entry
                structured = self.validation.validate_and_save(raw.id, extraction)

                # Audit: validation completed
                self.audit.log(
                    AuditLogCreate(
                        raw_entry_id=raw.id,
                        action=AuditAction.VALIDATION_COMPLETED,
                        actor="system",
                        status=AuditStatus.SUCCESS,
                    )
                )

                # 4. Low confidence or doubts: a person decides
                if extraction.needs_review and not auto_approve:
                    self.entries_repo.update_raw_entry_status(
                        raw.id,
                        EntryStatus.NEEDS_REVIEW.value,
                        structured.updated_at,
                    )
                    self.audit.log(
                        AuditLogCreate(
                            raw_entry_id=raw.id,
                            action=AuditAction.LOW_CONFIDENCE,
                            actor="system",
                            status=AuditStatus.WARNING,
                            error_message=(
                                f"Confidence {extraction.confidence:.2f} below threshold {LOW_CONFIDENCE_THRESHOLD}"
                                if extraction.confidence < LOW_CONFIDENCE_THRESHOLD
                                else f"Doubts: {', '.join(extraction.doubts)}"
                            ),
                        )
                    )
                else:
                    self.entries_repo.update_raw_entry_status(
                        raw.id,
                        EntryStatus.PROCESSED.value,
                        structured.updated_at,
                    )
                    if structured.validation_status == ValidationStatus.NEEDS_REVIEW:
                        self.entries_repo.update_structured_entry(
                            structured_entry_id=structured.id,
                            entry_type=structured.entry_type.value,
                            project=structured.project,
                            summary=structured.summary,
                            confidence=structured.confidence,
                            structured_json=structured.structured_json,
                            validation_status=ValidationStatus.VALID.value,
                            updated_at=structured.updated_at,
                        )
                        structured = structured.model_copy(update={"validation_status": ValidationStatus.VALID})

                # 5. Generate Markdown note and record it in the same DB transaction.
                generated = self.markdown.generate_note(structured, text)

                # Audit: markdown generated
                self.audit.log(
                    AuditLogCreate(
                        raw_entry_id=raw.id,
                        action=AuditAction.MARKDOWN_GENERATED,
                        actor="system",
                        output_hash=generated.content_hash,
                        status=AuditStatus.SUCCESS,
                    )
                )
        except Exception:
            if structured is not None:
                note_path = self.config.notes_dir / f"{structured.id}.md"
                note_path.unlink(missing_ok=True)
            raise

        return self._entry_result(structured)

    def generate_daily_report(self, date_str: str) -> dict:
        """Generate a daily report for the given date.

        Args:
            date_str: Date in YYYY-MM-DD format.

        Returns:
            Dict with report_id, file_path, entry_count, status.
        """
        report = self.report.generate_daily_report(date_str)

        # Audit: report generated
        self.audit.log(
            AuditLogCreate(
                action=AuditAction.REPORT_GENERATED,
                actor="system",
                method="daily_report",
                status=AuditStatus.SUCCESS,
            )
        )

        entry_ids = json.loads(report.source_entry_ids_json)

        return {
            "report_id": report.id,
            "file_path": report.file_path,
            "entry_count": len(entry_ids),
            "date": date_str,
            "status": "ok",
        }

    def generate_weekly_report(self, date_str: str) -> dict:
        """Generate a weekly report for the week containing the given date.

        Args:
            date_str: Date in YYYY-MM-DD format.

        Returns:
            Dict with report_id, file_path, entry_count, date_start, date_end, status.
        """
        report = self.report.generate_weekly_report(date_str)

        # Audit: report generated
        self.audit.log(
            AuditLogCreate(
                action=AuditAction.REPORT_GENERATED,
                actor="system",
                method="weekly_report",
                status=AuditStatus.SUCCESS,
            )
        )

        entry_ids = json.loads(report.source_entry_ids_json)

        return {
            "report_id": report.id,
            "file_path": report.file_path,
            "entry_count": len(entry_ids),
            "date_start": report.date_start,
            "date_end": report.date_end,
            "status": "ok",
        }

    def generate_project_report(self, project: str) -> dict:
        """Generate a project report for the given project name.

        Args:
            project: The name of the project.

        Returns:
            Dict with report_id, file_path, entry_count, project, status.
        """
        report = self.report.generate_project_report(project)

        # Audit: report generated
        self.audit.log(
            AuditLogCreate(
                action=AuditAction.REPORT_GENERATED,
                actor="system",
                method="project_report",
                status=AuditStatus.SUCCESS,
            )
        )

        entry_ids = json.loads(report.source_entry_ids_json)

        return {
            "report_id": report.id,
            "file_path": report.file_path,
            "entry_count": len(entry_ids),
            "project": project,
            "status": "ok",
        }

    def generate_decisions_report(self, project: str | None = None, since: str | None = None) -> dict:
        """Generate a decisions report, optionally filtered by project and since date."""
        report = self.report.generate_decisions_report(project=project, since=since)

        self.audit.log(
            AuditLogCreate(
                action=AuditAction.REPORT_GENERATED,
                actor="system",
                method="decisions_report",
                status=AuditStatus.SUCCESS,
            )
        )

        entry_ids = json.loads(report.source_entry_ids_json)

        return {
            "report_id": report.id,
            "file_path": report.file_path,
            "entry_count": len(entry_ids),
            "project": project,
            "since": since,
            "status": "ok",
        }

    def generate_tasks_report(self, project: str | None = None) -> dict:
        """Generate a pending tasks report, optionally filtered by project."""
        report = self.report.generate_tasks_report(project=project)

        self.audit.log(
            AuditLogCreate(
                action=AuditAction.REPORT_GENERATED,
                actor="system",
                method="tasks_report",
                status=AuditStatus.SUCCESS,
            )
        )

        entry_ids = json.loads(report.source_entry_ids_json)

        return {
            "report_id": report.id,
            "file_path": report.file_path,
            "entry_count": len(entry_ids),
            "project": project,
            "status": "ok",
        }

    def list_review_entries(self) -> list[dict]:
        """List entries currently waiting for human review."""
        return [self._format_review_entry(row) for row in self.entries_repo.list_entries_needing_review()]

    def get_review_entry(self, structured_entry_id: str) -> dict:
        """Get one entry currently waiting for human review."""
        row = self.entries_repo.get_review_entry(structured_entry_id)
        if row is None:
            raise ValueError(f"No review entry found for structured entry ID '{structured_entry_id}'.")
        return self._format_review_entry(row)

    def get_review_history(self, structured_entry_id: str) -> dict:
        """Get audit history for the raw entry linked to a structured entry."""
        row = self.entries_repo.get_review_candidate(structured_entry_id)
        if row is None:
            raise ValueError(f"No structured entry found for ID '{structured_entry_id}'.")

        logs = self.audit.get_logs_for_entry(row["raw_entry_id"])
        return {
            "structured_entry_id": row["structured_entry_id"],
            "raw_entry_id": row["raw_entry_id"],
            "events": [
                {
                    "created_at": log.created_at,
                    "action": log.action.value,
                    "status": log.status.value,
                    "actor": log.actor,
                    "method": log.method,
                    "model_name": log.model_name,
                    "prompt_version": log.prompt_version,
                    "error_message": log.error_message,
                }
                for log in logs
            ],
        }

    def approve_review_entry(self, structured_entry_id: str) -> dict:
        """Approve one entry currently waiting for human review."""
        row = self.entries_repo.get_review_candidate(structured_entry_id)
        if row is None:
            raise ValueError(f"No structured entry found for ID '{structured_entry_id}'.")

        if row["raw_status"] != "needs_review" and row["validation_status"] != "needs_review":
            return {
                "status": "already_processed",
                "structured_entry_id": row["structured_entry_id"],
                "raw_entry_id": row["raw_entry_id"],
                "message": "Entry is not in review; it is already processed or valid.",
            }

        updated_at = datetime.now(UTC).isoformat()
        with self.db.transaction():
            self.entries_repo.mark_review_entry_approved(
                structured_entry_id=row["structured_entry_id"],
                raw_entry_id=row["raw_entry_id"],
                updated_at=updated_at,
            )
            self.audit.log(
                AuditLogCreate(
                    raw_entry_id=row["raw_entry_id"],
                    action=AuditAction.REVIEW_APPROVED,
                    actor="user",
                    method="human_review",
                    status=AuditStatus.SUCCESS,
                )
            )

        projection = self.rebuild_note(structured_entry_id)
        return {
            **projection,
            "status": "approved",
            "structured_entry_id": row["structured_entry_id"],
            "raw_entry_id": row["raw_entry_id"],
            "message": "Entry approved and removed from review queue.",
        }

    def reject_review_entry(self, structured_entry_id: str) -> dict:
        """Reject one entry currently waiting for human review."""
        row = self.entries_repo.get_review_candidate(structured_entry_id)
        if row is None:
            raise ValueError(f"No structured entry found for ID '{structured_entry_id}'.")

        if row["raw_status"] != "needs_review" and row["validation_status"] != "needs_review":
            return {
                "status": "already_processed",
                "structured_entry_id": row["structured_entry_id"],
                "raw_entry_id": row["raw_entry_id"],
                "message": "Entry is not in review; it is already processed, valid, or invalid.",
            }

        updated_at = datetime.now(UTC).isoformat()
        with self.db.transaction():
            self.entries_repo.mark_review_entry_rejected(
                structured_entry_id=row["structured_entry_id"],
                raw_entry_id=row["raw_entry_id"],
                updated_at=updated_at,
            )
            self.audit.log(
                AuditLogCreate(
                    raw_entry_id=row["raw_entry_id"],
                    action=AuditAction.REVIEW_REJECTED,
                    actor="user",
                    method="human_review",
                    status=AuditStatus.SUCCESS,
                )
            )

        projection = self.rebuild_note(structured_entry_id)
        return {
            **projection,
            "status": "rejected",
            "structured_entry_id": row["structured_entry_id"],
            "raw_entry_id": row["raw_entry_id"],
            "message": "Entry rejected and removed from review queue.",
        }

    def edit_review_entry(
        self,
        structured_entry_id: str,
        *,
        summary: str | None = None,
        project: str | None = None,
        entry_type: str | None = None,
        types: list[str] | None = None,
        areas: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> dict:
        """Edit structured fields of an entry, preserving raw content and recording a revision.

        Args:
            structured_entry_id: ID of the structured entry to edit.
            summary: New summary text (optional).
            project: New project name (optional). Pass "" to clear to NULL.
            entry_type: New single entry type (optional).
            types: New list of types, main one first (optional); replaces entry_type.
            areas: New list of life areas (optional). Pass [] to clear.
            tags: New list of tags (optional). Pass [] to clear.

        Returns:
            Dict with before/after snapshots, changed_fields, structured_entry_id, message.
        """
        if types is None and entry_type is not None:
            types = [entry_type]
        if all(value is None for value in (summary, project, types, areas, tags)):
            raise ValueError("Specify at least one field to edit (summary, project, types, areas, tags).")

        # Validate field values before any DB access
        if summary is not None and not summary.strip():
            raise ValueError("summary must not be empty.")
        if types is not None and not types:
            raise ValueError("an entry needs at least one type.")
        new_types = _check_types(types) if types is not None else None
        # get_entry_detail enforces deleted_at IS NULL on both tables, so it
        # naturally blocks edits on soft-deleted entries and provides raw_content.
        detail = self.entries_repo.get_entry_detail(structured_entry_id)
        if detail is None:
            raise ValueError(f"No structured entry found for ID '{structured_entry_id}'.")

        raw_content = detail["raw_content"]

        # Fetch as StructuredEntry for type-safe model_copy
        structured = self.entries_repo.get_structured_entry(structured_entry_id)
        if structured is None:  # pragma: no cover
            raise RuntimeError(f"Inconsistency: structured entry '{structured_entry_id}' missing after detail fetch.")

        # Parse current structured_json to keep embedded fields in sync
        payload = payload_of(structured.structured_json)
        before = _editable_fields(structured)
        new_areas = None
        if areas is not None:
            # An area archived since can stay on the entry, but not be added to it.
            resolved = [area if area in before["areas"] else self.areas.resolve(area) for area in areas]
            new_areas = _check_areas(list(dict.fromkeys(resolved)))

        new_summary = summary if summary is not None else structured.summary
        new_project = (project.strip() or None) if project is not None else structured.project
        new_types = new_types or before["types"]
        new_entry_type = EntryType(new_types[0])
        after = {
            "summary": new_summary,
            "project": new_project,
            "entry_type": new_entry_type.value,
            "types": new_types,
            "areas": new_areas if new_areas is not None else before["areas"],
            "tags": merge_tags(tags) if tags is not None else before["tags"],
        }

        # Fields the user did not touch are left out, so an old payload gains nothing new.
        payload.update({key: after[key] for key in ("summary", "project", "entry_type")})
        payload.update({key: after[key] for key in ("types", "areas", "tags") if after[key] != before[key]})
        if "types" in payload:
            payload["types"] = after["types"]
        new_structured_json = json.dumps(payload, ensure_ascii=False)

        updated_at = datetime.now(UTC).isoformat()

        # Snapshots must not contain raw content (enforced by schema validator)
        before_dict = {
            "id": structured.id,
            "raw_entry_id": structured.raw_entry_id,
            "entry_type": structured.entry_type.value,
            "project": structured.project,
            "summary": structured.summary,
            "confidence": structured.confidence,
            "structured_json": structured.structured_json,
            "validation_status": structured.validation_status.value,
            "created_at": structured.created_at,
            "updated_at": structured.updated_at,
        }
        after_dict = {
            "id": structured.id,
            "raw_entry_id": structured.raw_entry_id,
            "entry_type": new_entry_type.value,
            "project": new_project,
            "summary": new_summary,
            "confidence": structured.confidence,
            "structured_json": new_structured_json,
            "validation_status": structured.validation_status.value,
            "created_at": structured.created_at,
            "updated_at": updated_at,
        }

        changed_fields = [
            key
            for key in ["entry_type", "project", "summary", "structured_json"]
            if before_dict[key] != after_dict[key]
        ]
        # The lists live inside structured_json; name them so reprocessing knows what the user chose.
        if before["types"][1:] != after["types"][1:]:
            changed_fields.append("types")
        changed_fields.extend(key for key in ("areas", "tags") if before[key] != after[key])

        # Early return when nothing actually changed — avoids polluting audit history
        if not changed_fields:
            return {
                "structured_entry_id": structured_entry_id,
                "raw_entry_id": structured.raw_entry_id,
                "before": before,
                "after": after,
                "changed_fields": [],
                "message": "No changes detected.",
            }

        updated_structured = structured.model_copy(
            update={
                "entry_type": new_entry_type,
                "project": new_project,
                "summary": new_summary,
                "structured_json": new_structured_json,
                "updated_at": updated_at,
            }
        )

        with self.db.transaction():
            self.entries_repo.update_structured_entry(
                structured_entry_id=structured_entry_id,
                entry_type=new_entry_type.value,
                project=new_project,
                summary=new_summary,
                confidence=structured.confidence,
                structured_json=new_structured_json,
                validation_status=structured.validation_status.value,
                updated_at=updated_at,
            )
            self.revisions_repo.create_revision(
                StructuredEntryRevision(
                    structured_entry_id=structured_entry_id,
                    raw_entry_id=structured.raw_entry_id,
                    before_json=json.dumps(before_dict, ensure_ascii=False),
                    after_json=json.dumps(after_dict, ensure_ascii=False),
                    changed_fields_json=json.dumps(changed_fields, ensure_ascii=False),
                    reason="review_edit",
                    actor="user",
                )
            )
            self.audit.log(
                AuditLogCreate(
                    raw_entry_id=structured.raw_entry_id,
                    action=AuditAction.REVIEW_EDITED,
                    actor="user",
                    method="human_review",
                    status=AuditStatus.SUCCESS,
                )
            )

        # Markdown is regenerated outside the transaction so a write failure
        # does not roll back the DB update. The DB is the source of truth;
        # the .md is a projection that can be rebuilt. (Same pattern as ReprocessService.)
        projection = self.markdown.refresh_note(updated_structured, raw_content)

        return {
            "structured_entry_id": structured_entry_id,
            "raw_entry_id": structured.raw_entry_id,
            "before": before,
            "after": after,
            "changed_fields": changed_fields,
            "message": f"Entry updated. {len(changed_fields)} field(s) changed.",
            **projection,
        }

    def rebuild_note(self, structured_entry_id: str) -> dict:
        """Rebuild one active note from SQLite without rerunning extraction."""
        detail = self.get_entry_detail(structured_entry_id)
        entry = self.entries_repo.get_structured_entry(structured_entry_id)
        if entry is None:
            raise ValueError(f"No structured entry found for ID '{structured_entry_id}'.")
        return self.markdown.refresh_note(entry, detail["raw_content"])

    # --- Entries List / Show / Search ---

    def list_entries(
        self,
        *,
        entry_type: str | None = None,
        project: str | None = None,
        area: str | None = None,
        validation_status: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """List structured entries with optional filters."""
        rows = self.entries_repo.list_entries(
            entry_type=entry_type,
            project=project,
            area=self.areas.resolve(area) if area else None,
            validation_status=validation_status,
            limit=limit,
        )
        return [self._format_entry_row(row) for row in rows]

    def get_entry_detail(self, structured_entry_id: str) -> dict:
        """Get full detail for one structured entry."""
        row = self.entries_repo.get_entry_detail(structured_entry_id)
        if row is None:
            raise ValueError(f"No entry found for structured entry ID '{structured_entry_id}'.")
        result = self._format_entry_row(row)
        result["updated_at"] = row["updated_at"]
        result["raw_content"] = row["raw_content"]
        return result

    def search_entries(
        self,
        query: str,
        *,
        entry_type: str | None = None,
        project: str | None = None,
        area: str | None = None,
        validation_status: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """Search entries by text across raw content, summary, project, and structured_json."""
        rows = self.entries_repo.search_entries(
            query,
            entry_type=entry_type,
            project=project,
            area=self.areas.resolve(area) if area else None,
            validation_status=validation_status,
            limit=limit,
        )
        results = []
        for row in rows:
            entry = self._format_entry_row(row)
            entry["raw_content"] = row["raw_content"]
            entry["match_source"] = row.get("match_source", "unknown")
            entry["match"] = row["match"]
            results.append(entry)
        return results

    def rebuild_search_index(self) -> int:
        """Rebuild the journal full-text index from the database; return indexed entries."""
        return self.entries_repo.rebuild_search_index()

    # --- Delete / Restore / Purge ---

    def delete_entry(self, structured_entry_id: str, *, method: str = "cli") -> dict:
        """Soft-delete an entry by structured entry ID."""
        deleted_at = datetime.now(UTC).isoformat()
        with self.db.transaction():
            raw_entry_id = self.entries_repo.soft_delete_entry(structured_entry_id, deleted_at)
            if raw_entry_id is None:
                raise ValueError(f"No active entry found for structured entry ID '{structured_entry_id}'.")
            self.audit.log(
                AuditLogCreate(
                    raw_entry_id=raw_entry_id,
                    action=AuditAction.ENTRY_DELETED,
                    actor="user",
                    method=method,
                    status=AuditStatus.SUCCESS,
                )
            )
        return {
            "status": "deleted",
            "structured_entry_id": structured_entry_id,
            "raw_entry_id": raw_entry_id,
            "message": "Entry soft-deleted. Use 'pie entries restore' to undo.",
        }

    def restore_entry(self, structured_entry_id: str, *, method: str = "cli") -> dict:
        """Restore a soft-deleted entry by structured entry ID."""
        with self.db.transaction():
            raw_entry_id = self.entries_repo.restore_entry(structured_entry_id)
            if raw_entry_id is None:
                raise ValueError(f"No deleted entry found for structured entry ID '{structured_entry_id}'.")
            self.audit.log(
                AuditLogCreate(
                    raw_entry_id=raw_entry_id,
                    action=AuditAction.ENTRY_RESTORED,
                    actor="user",
                    method=method,
                    status=AuditStatus.SUCCESS,
                )
            )
        return {
            "status": "restored",
            "structured_entry_id": structured_entry_id,
            "raw_entry_id": raw_entry_id,
            "message": "Entry restored successfully.",
        }

    def purge_deleted(self, days_old: int = 30) -> dict:
        """Permanently delete entries that were soft-deleted more than N days ago."""
        from datetime import timedelta

        cutoff = (datetime.now(UTC) - timedelta(days=days_old)).isoformat()
        with self.db.transaction():
            count, failed_files = self.entries_repo.purge_deleted_entries(cutoff, notes_dir=self.config.notes_dir)
            self.audit.log(
                AuditLogCreate(
                    action=AuditAction.ENTRIES_PURGED,
                    actor="user",
                    method="cli",
                    status=AuditStatus.SUCCESS,
                    error_message=f"Purged {count} entries older than {days_old} days.",
                )
            )
        return {
            "status": "purged",
            "count": count,
            "days_old": days_old,
            "message": f"Permanently deleted {count} entries soft-deleted more than {days_old} days ago.",
            "unlink_failures": failed_files,
        }

    def close(self) -> None:
        """Close database connection."""
        self.db.close()

    def create_backup(self) -> dict:
        """Create a secure backup of the SQLite database."""
        path = self.backup_export.create_backup()
        return {
            "backup_path": str(path),
            "status": "ok",
        }

    def prune_backups(self, keep: int) -> list[str]:
        """Delete all but the newest `keep` database backups; return the deleted paths."""
        return [str(path) for path in self.backup_export.prune_backups(keep)]

    def export_json(self) -> dict:
        """Export core database tables to a portable JSON format."""
        path = self.backup_export.export_json()
        return {
            "export_path": str(path),
            "status": "ok",
        }

    def export_markdown(self) -> dict:
        """Export structured entries grouped by entry_type as Markdown."""
        path = self.backup_export.export_markdown()
        return {
            "export_path": str(path),
            "status": "ok",
        }

    def reprocess_entry(self, structured_entry_id: str, dry_run: bool = True) -> dict:
        """Reprocess a single structured entry by re-running extraction."""
        return self.reprocess.reprocess_entry(structured_entry_id, dry_run=dry_run)

    def reprocess_entries_by_status(self, status: str, limit: int = 20, dry_run: bool = True) -> dict:
        """Reprocess structured entries filtered by status."""
        ids = self.entries_repo.list_entries_by_status(status, limit=limit)
        applied = []
        failed = []
        for structured_entry_id in ids:
            try:
                applied.append(self.reprocess.reprocess_entry(structured_entry_id, dry_run=dry_run))
            except Exception as exc:
                failed.append(
                    {
                        "structured_entry_id": structured_entry_id,
                        "error": self._summarize_error(exc),
                    }
                )
        return {
            "selected_ids": ids,
            "applied": applied,
            "failed": failed,
            "dry_run": dry_run,
        }

    @staticmethod
    def _format_review_entry(row: dict) -> dict:
        """Convert a review query row into CLI-friendly data."""
        return {
            "structured_entry_id": row["structured_entry_id"],
            "raw_entry_id": row["raw_entry_id"],
            "entry_type": row["entry_type"],
            "types": entry_types(row["entry_type"], row.get("structured_json")),
            "areas": entry_areas(row.get("structured_json")),
            "project": row["project"],
            "summary": row["summary"],
            "confidence": row["confidence"],
            "tags": entry_tags(row.get("structured_json")),
            "validation_status": row["validation_status"],
            "raw_content": row["raw_content"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _format_entry_row(row: dict) -> dict:
        """Convert an entries query row into CLI-friendly data."""
        return {
            "structured_entry_id": row["structured_entry_id"],
            "raw_entry_id": row["raw_entry_id"],
            "entry_type": row["entry_type"],
            "types": entry_types(row["entry_type"], row.get("structured_json")),
            "areas": entry_areas(row.get("structured_json")),
            "project": row["project"],
            "summary": row["summary"],
            "confidence": row["confidence"],
            "tags": entry_tags(row.get("structured_json")),
            "validation_status": row["validation_status"],
            "structured_json": row.get("structured_json", "{}"),
            "created_at": row["created_at"],
        }

    @staticmethod
    def _summarize_error(exc: Exception, raw_text: str | None = None) -> str:
        """Summarize extraction errors for audit logs without storing raw input."""
        message = " ".join(str(exc).split())
        if raw_text:
            message = message.replace(raw_text, "[redacted input]")
        if len(message) > 240:
            return f"{message[:237]}..."
        return message


def _check_types(types: list[str]) -> list[str]:
    values = list(dict.fromkeys(EntryType(value).value for value in types))
    if len(values) > MAX_TYPES:
        raise ValueError(f"an entry can have at most {MAX_TYPES} types.")
    return values


def _check_areas(areas: list[str]) -> list[str]:
    if len(areas) > MAX_AREAS:
        raise ValueError(f"an entry can have at most {MAX_AREAS} areas.")
    return areas


def _editable_fields(entry: StructuredEntry) -> dict:
    """The fields a person can edit, as they are now."""
    return {
        "summary": entry.summary,
        "project": entry.project,
        "entry_type": entry.entry_type.value,
        "types": entry_types(entry.entry_type, entry.structured_json),
        "areas": entry_areas(entry.structured_json),
        "tags": entry_tags(entry.structured_json),
    }


def check_extractor_backend(
    config: Config,
    http_client: OllamaClient | None = None,
    deep: bool = False,
) -> dict:
    """Check the configured extractor backend(s) without creating database entries."""
    checks = [_check_backend(name, config, http_client, deep) for name in config.extractor_backends]
    if len(checks) == 1:
        return checks[0]
    return {
        "ok": bool(checks) and all(check["ok"] for check in checks),
        "backend": config.extractor_backend,
        "message": " | ".join(f"{check['backend']}: {check['message']}" for check in checks) or "No extractor backend.",
        "model_name": ", ".join(check["model_name"] or "-" for check in checks) or None,
        "prompt_version": next((check["prompt_version"] for check in checks if check["prompt_version"]), None),
        "warnings": [warning for check in checks for warning in check["warnings"]],
    }


def _check_backend(name: str, config: Config, http_client: OllamaClient | None, deep: bool) -> dict:
    result = {"ok": False, "backend": name, "model_name": None, "prompt_version": None, "warnings": []}
    if name == "fake":
        return {**result, "ok": True, "message": "FakeExtractor is available.", "model_name": "FakeExtractor"}
    try:
        extractor = build_backend(name, config, lambda: CategorizationContext(areas=[]))
    except ValueError as exc:
        model = config.ollama_model or None if name == "ollama" else None
        return {**result, "message": str(exc), "model_name": model}
    if name == "ollama":
        if http_client is not None:
            extractor.http_client = http_client
        health = extractor.deep_health_check() if deep else extractor.health_check()
        return {
            **result,
            "ok": health.ok,
            "message": health.message,
            "model_name": health.model_name,
            "prompt_version": health.prompt_version,
            "warnings": health.warnings,
        }

    ok, message = extractor.health_check()
    if ok and deep:
        try:
            extractor.extract(_SYNTHETIC_TEXT)
            message += " Test extraction succeeded."
        except ExtractorError as exc:
            ok, message = False, f"Test extraction failed: {exc}"
    return {
        **result,
        "ok": ok,
        "message": message,
        "model_name": extractor.model_name,
        "prompt_version": extractor.prompt_version,
    }


_SYNTHETIC_TEXT = "Decidi usar SQLite para o projeto PIE."
