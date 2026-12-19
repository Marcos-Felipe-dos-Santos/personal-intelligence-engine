"""Record and prune MCP tool calls without storing what was searched.

A query is stored as HMAC-SHA256 under a 32-byte key kept in
`$PIE_HOME/secrets/audit.key` (created owner-only on first use) plus its
length. Anyone with the database but not the key cannot test guesses against
the hashes; the owner can still tell that the same query was repeated.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.storage.filesystem import restrict_to_owner

KEY_BYTES = 32
DEFAULT_RETENTION_DAYS = 180
MAX_PARAM_TEXT = 100
_TIMESTAMP = "%Y-%m-%d %H:%M:%S"


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(_TIMESTAMP)


def _check_params(value: object, path: str = "params") -> None:
    """Reject long strings so free text (a query, a note) cannot slip into params_json."""
    if isinstance(value, str):
        if len(value) > MAX_PARAM_TEXT:
            raise ValueError(f"{path} holds {len(value)} characters of text; params take filters and ids only")
    elif isinstance(value, Mapping):
        for key, item in value.items():
            _check_params(item, f"{path}.{key}")
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            _check_params(item, f"{path}[{index}]")


class AccessLog:
    """The mcp_access_log table and its HMAC key."""

    def __init__(self, db: Database, key_path: Path) -> None:
        self._db = db
        self._key_path = Path(key_path)
        self._key: bytes | None = None

    def _load_key(self) -> bytes:
        if self._key is not None:
            return self._key
        path = self._key_path
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                path.parent.chmod(0o700)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(secrets.token_bytes(KEY_BYTES))
        restrict_to_owner(path)
        key = path.read_bytes()
        if len(key) != KEY_BYTES:
            raise ValueError(f"audit key at {path} must be {KEY_BYTES} bytes")
        self._key = key
        return key

    def query_hmac(self, query: str) -> str:
        return hmac.new(self._load_key(), query.encode("utf-8"), hashlib.sha256).hexdigest()

    def record(
        self,
        *,
        tool: str,
        query: str | None,
        params: Mapping[str, object],
        status: str,
        returned_ids: Iterable[object] = (),
        chars_returned: int = 0,
        error_code: str | None = None,
        duration_ms: int | None = None,
        session_id: str | None = None,
        now: datetime | None = None,
    ) -> str:
        """Insert one access row and commit it; return its id."""
        _check_params(dict(params))
        entry_id = str(uuid.uuid4())
        with self._db.transaction():
            self._db.execute(
                """
                INSERT INTO mcp_access_log (
                    id, created_at, session_id, tool, params_json, query_hmac, query_len,
                    returned_ids_json, chars_returned, status, error_code, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    entry_id,
                    _timestamp(now or datetime.now(UTC)),
                    session_id,
                    tool,
                    json.dumps(dict(params), ensure_ascii=False, sort_keys=True),
                    self.query_hmac(query) if query is not None else None,
                    len(query) if query is not None else None,
                    json.dumps(list(returned_ids)),
                    chars_returned,
                    status,
                    error_code,
                    duration_ms,
                ),
            )
        return entry_id

    def entries(self, *, since: datetime | None = None, limit: int = 100) -> list[dict]:
        clauses, params = [], []
        if since is not None:
            clauses.append("created_at >= ?")
            params.append(_timestamp(since))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._db.fetchall(
            f"SELECT * FROM mcp_access_log {where} ORDER BY created_at DESC, id LIMIT ?;", (*params, limit)
        )
        return [dict(row) for row in rows]

    def count_older_than(self, older_than_days: int, *, now: datetime | None = None) -> int:
        cutoff = self._cutoff(older_than_days, now)
        return self._db.fetchone("SELECT COUNT(*) AS n FROM mcp_access_log WHERE created_at < ?;", (cutoff,))["n"]

    def prune(self, *, older_than_days: int = DEFAULT_RETENTION_DAYS, now: datetime | None = None) -> int:
        """Delete rows older than the retention and record the prune itself; return rows removed."""
        moment = now or datetime.now(UTC)
        cutoff = self._cutoff(older_than_days, moment)
        with self._db.transaction():
            removed = self._db.execute("DELETE FROM mcp_access_log WHERE created_at < ?;", (cutoff,)).rowcount
            self.record(
                tool="audit_prune",
                query=None,
                params={"older_than_days": older_than_days, "removed": removed},
                status="success",
                now=moment,
            )
        return removed

    @staticmethod
    def _cutoff(older_than_days: int, now: datetime | None) -> str:
        if older_than_days < 1:
            raise ValueError("older_than_days must be at least 1")
        return _timestamp((now or datetime.now(UTC)) - timedelta(days=older_than_days))
