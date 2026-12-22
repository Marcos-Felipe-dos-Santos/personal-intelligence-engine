"""Capture: save the raw text before anything else can go wrong.

`save` is what `pie add` does before extraction. `capture` is for channels
that must not wait for the AI: the text, the duplicate check and the queue row
are written in one transaction, and a worker (queue_service) does the rest.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from personal_intelligence_engine.app.domain.schemas import AuditLogCreate, RawEntry, RawEntryCreate
from personal_intelligence_engine.app.domain.types import AuditAction, AuditStatus
from personal_intelligence_engine.app.repositories.captures_repository import CapturesRepository
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.services.audit_service import AuditService
from personal_intelligence_engine.app.services.curation import (
    encode_overrides,
    is_private,
    is_private_late,
    is_private_text,
    mark_private,
)
from personal_intelligence_engine.app.services.ingestion_service import IngestionService


@dataclass(frozen=True)
class Captured:
    raw_entry_id: str
    created: bool  # False when this message had already been captured


class CaptureService:
    def __init__(
        self, db: Database, ingestion: IngestionService, audit: AuditService, captures: CapturesRepository
    ) -> None:
        self._db = db
        self._ingestion = ingestion
        self._audit = audit
        self._captures = captures

    def save(self, text: str, source: str, metadata_json: str, *, method: str, private: bool = False) -> RawEntry:
        """Persist the raw text and its audit entry, committed on their own."""
        if not text.strip():
            raise ValueError("Input text cannot be empty.")
        if private or is_private_text(text):
            metadata_json = mark_private(metadata_json)
        with self._db.transaction():
            raw = self._ingestion.ingest(RawEntryCreate(content=text, source=source, metadata_json=metadata_json))
            self._audit.log(
                AuditLogCreate(
                    raw_entry_id=raw.id,
                    action=AuditAction.ENTRY_CREATED,
                    actor="system",
                    method=method,
                    input_hash=raw.content_hash,
                    status=AuditStatus.SUCCESS,
                )
            )
        return raw

    def capture(
        self,
        text: str,
        *,
        channel: str,
        external_id: str,
        reply: dict | None = None,
        private: bool = False,
        now: datetime | None = None,
    ) -> Captured:
        """Save a message once and queue it for categorization; safe to repeat for the same external_id."""
        with self._db.transaction():
            existing = self._captures.find(channel, external_id)
            if existing is not None:
                return Captured(existing, created=False)
            raw = self.save(text, channel, encode_overrides(None, None, None), method=channel, private=private)
            self._captures.insert(raw.id, channel, external_id, reply or {}, now or datetime.now(UTC))
        return Captured(raw.id, created=True)

    def make_private(self, channel: str, external_id: str) -> bool | None:
        """Mark a captured message as private from now on.

        Returns whether it was in time, before any attempt to categorize it, or
        None when the message was never captured.
        """
        with self._db.transaction():
            raw_entry_id = self._captures.find(channel, external_id)
            if raw_entry_id is None:
                return None
            item = self._captures.get(raw_entry_id)
            row = self._db.fetchone("SELECT metadata_json FROM raw_entries WHERE id = ?;", (raw_entry_id,))
            assert item is not None and row is not None
            if is_private(row["metadata_json"]):
                return not is_private_late(row["metadata_json"])
            late = item["attempts"] > 0
            self._db.execute(
                "UPDATE raw_entries SET metadata_json = ? WHERE id = ?;",
                (mark_private(row["metadata_json"] or "{}", late=late), raw_entry_id),
            )
            self._audit.log(
                AuditLogCreate(
                    raw_entry_id=raw_entry_id,
                    action=AuditAction.REVIEW_EDITED,
                    actor="user",
                    method=f"{channel}:private",
                    status=AuditStatus.SUCCESS,
                )
            )
        return not late
