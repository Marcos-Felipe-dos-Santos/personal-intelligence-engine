"""Queue worker: categorizes captured entries one at a time, exactly once.

An item is leased in one short transaction, the AI runs outside any
transaction, and the result is saved in another. If the process dies, the
lease expires and the item is taken again. A failure puts the item back with a
growing delay; the text is already safe in raw_entries.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from personal_intelligence_engine.app.domain.schemas import RawEntry
from personal_intelligence_engine.app.repositories.captures_repository import (
    DONE,
    FAILED,
    QUEUED,
    WORKING,
    CapturesRepository,
)
from personal_intelligence_engine.app.repositories.database import Database

# Longer than the slowest extractor is allowed to take.
LEASE = timedelta(minutes=15)
RETRY_DELAYS = [timedelta(minutes=m) for m in (1, 5, 15, 60, 180, 360)]
# About six days, enough for a weekly usage limit to pass in most cases.
MAX_ATTEMPTS = 30


@dataclass(frozen=True)
class Lease:
    raw: RawEntry
    lease_id: str
    attempts: int
    reply: dict


@dataclass(frozen=True)
class ProcessedCapture:
    raw_entry_id: str
    state: str  # done, queued (will be tried again) or failed (gave up)
    entry: dict | None = None
    reply: dict = field(default_factory=dict)


class QueueService:
    """`categorize` structures a raw entry (or returns the existing one); `give_up` records the final failure."""

    def __init__(
        self,
        db: Database,
        captures: CapturesRepository,
        *,
        categorize: Callable[[RawEntry], dict],
        give_up: Callable[[RawEntry, Exception], None],
        summarize_error: Callable[[Exception, str], str],
    ) -> None:
        self._db = db
        self._captures = captures
        self._categorize = categorize
        self._give_up = give_up
        self._summarize_error = summarize_error

    def status(self) -> dict:
        return self._captures.status()

    def claim_next(self, *, now: datetime | None = None) -> Lease | None:
        """Lease the next due item, or None when nothing is due."""
        now = now or datetime.now(UTC)
        with self._db.transaction():
            raw_entry_id = self._captures.next_due(now)
            return self._lease(raw_entry_id, now) if raw_entry_id is not None else None

    def process_next(self, *, now: datetime | None = None) -> ProcessedCapture | None:
        """Categorize the next due item; None when nothing is due. AI failures are kept, not raised."""
        lease = self.claim_next(now=now)
        if lease is None:
            return None
        try:
            entry = self._categorize(lease.raw)
        except Exception as exc:
            return self._failed(lease, exc, now or datetime.now(UTC))
        self._captures.finish(lease.raw.id, now or datetime.now(UTC))
        return ProcessedCapture(lease.raw.id, DONE, entry=entry, reply=lease.reply)

    def run_now(self, raw_entry_id: str, work: Callable[[], dict]) -> dict:
        """Run `work` for an entry a person asked to retry, unless a worker has it right now."""
        now = datetime.now(UTC)
        with self._db.transaction():
            item = self._captures.get(raw_entry_id)
            if item is None:
                lease = None
            elif item["state"] == WORKING and item["lease_until"] > now.isoformat():
                raise ValueError(f"Entry '{raw_entry_id}' is being processed right now; try again in a few minutes.")
            else:
                lease = self._lease(raw_entry_id, now)
        # A failed try by hand must not take the item from the worker.
        before = FAILED if item is not None and item["state"] == FAILED else QUEUED
        if lease is None:
            return work()
        try:
            result = work()
        except Exception as exc:
            error = self._summarize_error(exc, lease.raw.content)
            self._captures.release(
                raw_entry_id, lease.lease_id, state=before, error=error, next_attempt_at=now + RETRY_DELAYS[0], now=datetime.now(UTC)
            )
            raise
        self._captures.finish(raw_entry_id, datetime.now(UTC))
        return result

    def _lease(self, raw_entry_id: str, now: datetime) -> Lease:
        lease_id = self._captures.lease(raw_entry_id, now, now + LEASE)
        item = self._captures.get(raw_entry_id)
        raw = self._db.fetchone("SELECT * FROM raw_entries WHERE id = ?;", (raw_entry_id,))
        assert item is not None and raw is not None
        return Lease(RawEntry(**dict(raw)), lease_id, item["attempts"], json.loads(item["reply_json"]))

    def _failed(self, lease: Lease, exc: Exception, now: datetime) -> ProcessedCapture:
        gave_up = lease.attempts >= MAX_ATTEMPTS
        delay = RETRY_DELAYS[min(lease.attempts, len(RETRY_DELAYS)) - 1]
        still_ours = self._captures.release(
            lease.raw.id,
            lease.lease_id,
            state=FAILED if gave_up else QUEUED,
            error=self._summarize_error(exc, lease.raw.content),
            next_attempt_at=now + delay,
            now=now,
        )
        if gave_up and still_ours:
            self._give_up(lease.raw, exc)
        return ProcessedCapture(lease.raw.id, FAILED if gave_up else QUEUED, reply=lease.reply)
