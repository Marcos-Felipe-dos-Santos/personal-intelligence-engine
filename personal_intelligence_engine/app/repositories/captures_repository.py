"""Persistence of the capture queue (captures) and of channel health (channel_state)."""

from __future__ import annotations

import json
from datetime import datetime
from uuid import uuid4

from personal_intelligence_engine.app.repositories.database import Database

QUEUED, WORKING, DONE, FAILED = "queued", "working", "done", "failed"


class CapturesRepository:
    """Every timestamp is a UTC ISO 8601 string, so they compare as text."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def find(self, channel: str, external_id: str) -> str | None:
        row = self._db.fetchone(
            "SELECT raw_entry_id FROM captures WHERE channel = ? AND external_id = ?;", (channel, external_id)
        )
        return row["raw_entry_id"] if row is not None else None

    def get(self, raw_entry_id: str) -> dict | None:
        row = self._db.fetchone("SELECT * FROM captures WHERE raw_entry_id = ?;", (raw_entry_id,))
        return dict(row) if row is not None else None

    def insert(self, raw_entry_id: str, channel: str, external_id: str, reply: dict, now: datetime) -> None:
        at = now.isoformat()
        self._db.execute(
            "INSERT INTO captures (raw_entry_id, channel, external_id, next_attempt_at, reply_json, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?);",
            (raw_entry_id, channel, external_id, at, json.dumps(reply, ensure_ascii=False), at, at),
        )
        self._db.commit()

    def get_with_reply(self, raw_entry_id: str) -> dict | None:
        item = self.get(raw_entry_id)
        return {**item, "reply": json.loads(item["reply_json"])} if item is not None else None

    def set_reply(self, raw_entry_id: str, key: str, value: object) -> None:
        """Set one field of what the channel needs to answer; other threads may be setting another."""
        self._db.execute(
            "UPDATE captures SET reply_json = json_set(reply_json, '$.' || ?, json(?)) WHERE raw_entry_id = ?;",
            (key, json.dumps(value, ensure_ascii=False), raw_entry_id),
        )
        self._db.commit()

    def unanswered(self, channel: str, limit: int = 20) -> list[dict]:
        """Finished captures whose person was not told yet, oldest first."""
        rows = self._db.fetchall(
            """
            SELECT c.* FROM captures c JOIN raw_entries r ON r.id = c.raw_entry_id
            WHERE c.channel = ? AND c.state IN ('done', 'failed') AND r.deleted_at IS NULL
              AND json_extract(c.reply_json, '$.answered') IS NULL
            ORDER BY c.created_at LIMIT ?;
            """,
            (channel, limit),
        )
        return [{**dict(row), "reply": json.loads(row["reply_json"])} for row in rows]

    def next_due(self, now: datetime) -> str | None:
        """The oldest item waiting for its turn, or whose worker went silent."""
        row = self._db.fetchone(
            """
            SELECT c.raw_entry_id FROM captures c JOIN raw_entries r ON r.id = c.raw_entry_id
            WHERE r.deleted_at IS NULL
              AND ((c.state = 'queued' AND c.next_attempt_at <= ?) OR (c.state = 'working' AND c.lease_until <= ?))
            ORDER BY c.next_attempt_at, c.created_at LIMIT 1;
            """,
            (now.isoformat(), now.isoformat()),
        )
        return row["raw_entry_id"] if row is not None else None

    def lease(self, raw_entry_id: str, now: datetime, until: datetime) -> str:
        """Take an item (inside a transaction that checked it is free); return the lease id."""
        lease_id = str(uuid4())
        self._db.execute(
            "UPDATE captures SET state = 'working', attempts = attempts + 1, lease_id = ?, lease_until = ?, "
            "updated_at = ? WHERE raw_entry_id = ?;",
            (lease_id, until.isoformat(), now.isoformat(), raw_entry_id),
        )
        return lease_id

    def finish(self, raw_entry_id: str, now: datetime) -> None:
        self._db.execute(
            "UPDATE captures SET state = 'done', lease_id = NULL, lease_until = NULL, last_error = NULL, "
            "updated_at = ? WHERE raw_entry_id = ?;",
            (now.isoformat(), raw_entry_id),
        )
        self._db.commit()

    def release(
        self, raw_entry_id: str, lease_id: str, *, state: str, error: str, next_attempt_at: datetime, now: datetime
    ) -> bool:
        """Give an item back after a failure; False when the lease was already lost to another worker."""
        cursor = self._db.execute(
            "UPDATE captures SET state = ?, lease_id = NULL, lease_until = NULL, last_error = ?, next_attempt_at = ?, "
            "updated_at = ? WHERE raw_entry_id = ? AND lease_id = ?;",
            (state, error, next_attempt_at.isoformat(), now.isoformat(), raw_entry_id, lease_id),
        )
        self._db.commit()
        return cursor.rowcount > 0

    def status(self) -> dict:
        """Counts per state, the oldest unfinished item and the last error, without any text."""
        rows = self._db.fetchall(
            "SELECT c.state, COUNT(*) AS n FROM captures c JOIN raw_entries r ON r.id = c.raw_entry_id "
            "WHERE r.deleted_at IS NULL GROUP BY c.state;"
        )
        counts = {row["state"]: row["n"] for row in rows}
        oldest = self._db.fetchone(
            "SELECT c.created_at, c.last_error FROM captures c JOIN raw_entries r ON r.id = c.raw_entry_id "
            "WHERE r.deleted_at IS NULL AND c.state IN ('queued', 'working') ORDER BY c.created_at LIMIT 1;"
        )
        return {
            "waiting": counts.get(QUEUED, 0) + counts.get(WORKING, 0),
            "done": counts.get(DONE, 0),
            "failed": counts.get(FAILED, 0),
            "oldest_waiting": oldest["created_at"] if oldest is not None else None,
            "last_error": oldest["last_error"] if oldest is not None else None,
        }

    def channel_ok(self, channel: str, now: datetime) -> None:
        self._db.execute(
            "INSERT INTO channel_state (channel, last_ok_at) VALUES (?, ?) "
            "ON CONFLICT (channel) DO UPDATE SET last_ok_at = excluded.last_ok_at;",
            (channel, now.isoformat()),
        )
        self._db.commit()

    def channel_error(self, channel: str, error: str, now: datetime) -> None:
        self._db.execute(
            "INSERT INTO channel_state (channel, last_error_at, last_error) VALUES (?, ?, ?) "
            "ON CONFLICT (channel) DO UPDATE SET last_error_at = excluded.last_error_at, last_error = excluded.last_error;",
            (channel, now.isoformat(), error),
        )
        self._db.commit()

    def private_until(self, channel: str) -> int | None:
        """Until when (Unix seconds) the next message of this channel is private."""
        row = self._db.fetchone("SELECT private_until FROM channel_state WHERE channel = ?;", (channel,))
        return row["private_until"] if row is not None else None

    def set_private_until(self, channel: str, until: int | None) -> None:
        self._db.execute(
            "INSERT INTO channel_state (channel, private_until) VALUES (?, ?) "
            "ON CONFLICT (channel) DO UPDATE SET private_until = excluded.private_until;",
            (channel, until),
        )
        self._db.commit()

    def channels(self) -> list[dict]:
        return [dict(row) for row in self._db.fetchall("SELECT * FROM channel_state ORDER BY channel;")]
