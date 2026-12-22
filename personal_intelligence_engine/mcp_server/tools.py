"""The PIE tools served over MCP, without the MCP SDK (so they are testable everywhere).

Reads use read-only connections (`storage.sqlite.connect_readonly`): a missing
database is reported, never created. Writes are limited to the access log (one
row per call, success or error) and, for `report`, a file without private
entries plus the `reports` row and audit entry of `pie report` (through ReportService and
AuditService on the writer connection; PIEApp is never built here).

The audit is fail-closed: if the access row cannot be written, the result is
not returned.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.domain.schemas import AuditLogCreate
from personal_intelligence_engine.app.domain.taxonomy import entry_areas, entry_types
from personal_intelligence_engine.app.domain.types import AuditAction, AuditStatus, EntryType, ValidationStatus
from personal_intelligence_engine.app.repositories.audit_repository import AuditRepository
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.repositories.entries_repository import EntriesRepository
from personal_intelligence_engine.app.repositories.reports_repository import ReportsRepository
from personal_intelligence_engine.app.services.access_log_service import AccessLog
from personal_intelligence_engine.app.services.areas_service import AreasService
from personal_intelligence_engine.app.services.audit_service import AuditService
from personal_intelligence_engine.app.services.report_service import ReportService
from personal_intelligence_engine.index.search import MAX_CONTEXT, MAX_TOP_K, get_chunk, search_docs
from personal_intelligence_engine.storage.fts import MATCH_ALL, locate_match, snippet_window
from personal_intelligence_engine.storage.sqlite import connect_readonly

logger = logging.getLogger(__name__)

MAX_QUERY_CHARS = 200
DEFAULT_TOP_K = 8
MAX_LIST_LIMIT = 50
MAX_ENTRY_CHARS = 4000
MAX_CHUNK_CHARS = 4000
MAX_REPORT_CHARS = 12_000
SNIPPET_CHARS = 300
REPORT_KINDS = ("daily", "weekly", "project", "decisions", "tasks")


class StartupError(RuntimeError):
    """The server cannot start: database missing or not migrated."""


class ToolInputError(ValueError):
    """A request the client can fix (unknown id, bad filter, empty query)."""

    def __init__(self, message: str, code: str = "invalid_input") -> None:
        super().__init__(message)
        self.code = code


class AuditUnavailableError(RuntimeError):
    """The access log could not be written, so the result is withheld."""


class _ReadOnlyDB:
    """The two read methods EntriesRepository needs, over a read-only connection."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self._conn.execute(sql, params).fetchall()

    def fetchone(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        return self._conn.execute(sql, params).fetchone()


def _cut(text: str | None, limit: int) -> tuple[str, bool]:
    text = text or ""
    return (text, False) if len(text) <= limit else (text[:limit], True)


def _check_query(query: str) -> str:
    query = (query or "").strip()
    if not query:
        raise ToolInputError("query is empty")
    if len(query) > MAX_QUERY_CHARS:
        raise ToolInputError(f"query is longer than {MAX_QUERY_CHARS} characters")
    return query


def _check_top_k(top_k: int, maximum: int = MAX_TOP_K) -> int:
    if not 1 <= top_k <= maximum:
        raise ToolInputError(f"top_k must be between 1 and {maximum}")
    return top_k


def _check_enum(value: str | None, enum: type, name: str) -> str | None:
    if value is None:
        return None
    allowed = [member.value for member in enum]
    if value not in allowed:
        raise ToolInputError(f"{name} must be one of: {', '.join(allowed)}")
    return value


class PIETools:
    """Open once per server process; every public method is one MCP tool."""

    def __init__(self, config: Config) -> None:
        self._config = config
        # MCP SDKs call tools from worker threads and sqlite3 connections are bound to
        # their thread, so each call opens its own connections, one call at a time.
        self._lock = threading.Lock()
        self._journal_conn: sqlite3.Connection | None = None
        self._log: AccessLog | None = None
        self._writer: Database | None = None

    @classmethod
    def open(cls, config: Config | None = None) -> PIETools:
        """Check that pie.db exists and is fully migrated (read-only check; nothing is created)."""
        config = config or Config()
        if not config.database_path.exists():
            raise StartupError(
                f"pie.db not found at {config.database_path}; create it with 'pie add' first (PIE_HOME set?)"
            )
        writer = Database(config)
        try:
            pending = writer.pending_migrations()
        finally:
            writer.close()
        if pending:
            raise StartupError(
                f"pie.db has pending migrations ({', '.join(pending)}); run any 'pie' command to apply them"
            )
        return cls(config)

    def close(self) -> None:
        """Nothing stays open between calls; kept so callers can treat this like a resource."""

    # --- audit wrapper ---------------------------------------------------------------

    def _run(
        self,
        tool: str,
        params: dict[str, Any],
        query: str | None,
        produce: Callable[[], tuple[dict, list]],
    ) -> dict:
        with self._lock:
            writer = Database(self._config)
            self._log = AccessLog(writer, self._config.audit_key_path)
            self._writer = writer
            try:
                return self._run_locked(tool, params, query, produce)
            finally:
                if self._journal_conn is not None:
                    self._journal_conn.close()
                self._journal_conn = self._log = self._writer = None
                writer.close()

    @property
    def _journal(self) -> sqlite3.Connection:
        """Read-only connection to the diary, opened on first use: document tools never open it."""
        if self._journal_conn is None:
            self._journal_conn = connect_readonly(self._config.database_path)
        return self._journal_conn

    @property
    def _entries(self) -> EntriesRepository:
        return EntriesRepository(_ReadOnlyDB(self._journal), include_private=False)  # type: ignore[arg-type]

    def _run_locked(
        self,
        tool: str,
        params: dict[str, Any],
        query: str | None,
        produce: Callable[[], tuple[dict, list]],
    ) -> dict:
        assert self._log is not None
        started = time.perf_counter()
        result: dict | None = None
        returned: list = []
        error: Exception | None = None
        try:
            result, returned = produce()
        except ToolInputError as exc:
            error = exc
        except Exception as exc:
            logger.exception("tool %s failed", tool)
            error = exc
        duration_ms = int((time.perf_counter() - started) * 1000)
        try:
            self._log.record(
                tool=tool,
                query=query,
                params={key: value for key, value in params.items() if value is not None},
                status="success" if error is None else "error",
                returned_ids=returned,
                chars_returned=len(json.dumps(result, ensure_ascii=False)) if result is not None else 0,
                error_code=None if error is None else getattr(error, "code", "internal_error"),
                duration_ms=duration_ms,
            )
        except Exception as exc:
            logger.error("access log write failed for %s: %s", tool, exc)
            raise AuditUnavailableError("access log unavailable; result withheld") from exc
        if error is not None:
            raise error
        assert result is not None
        return result

    # --- journal -----------------------------------------------------------------------

    def _area(self, area: str | None) -> str | None:
        if area is None:
            return None
        try:
            return AreasService(_ReadOnlyDB(self._journal)).resolve(area)  # type: ignore[arg-type]
        except ValueError as exc:
            raise ToolInputError(str(exc)) from exc

    def search_memory(
        self,
        query: str,
        *,
        project: str | None = None,
        entry_type: str | None = None,
        area: str | None = None,
        top_k: int = DEFAULT_TOP_K,
    ) -> dict:
        def produce() -> tuple[dict, list]:
            text = _check_query(query)
            _check_top_k(top_k)
            _check_enum(entry_type, EntryType, "entry_type")
            area_id = self._area(area)
            rows = self._entries.search_entries(text, entry_type=entry_type, project=project, area=area_id, limit=top_k)
            entries = []
            for row in rows:
                content = " ".join((row["raw_content"] or "").split())
                start, end = snippet_window(content, locate_match(content, text, row["match"]), SNIPPET_CHARS)
                entries.append(
                    {
                        "structured_entry_id": row["structured_entry_id"],
                        "entry_type": row["entry_type"],
                        "types": entry_types(row["entry_type"], row["structured_json"]),
                        "areas": entry_areas(row["structured_json"]),
                        "project": row["project"],
                        "summary": row["summary"],
                        "validation_status": row["validation_status"],
                        "created_at": row["created_at"],
                        "match_source": row["match_source"],
                        "snippet": content[start:end],
                    }
                )
            match = rows[0]["match"] if rows else MATCH_ALL
            return {"match": match, "entries": entries}, [e["structured_entry_id"] for e in entries]

        return self._run(
            "search_memory", {"project": project, "entry_type": entry_type, "area": area, "top_k": top_k}, query, produce
        )

    def get_entry(self, structured_entry_id: str) -> dict:
        def produce() -> tuple[dict, list]:
            row = self._entries.get_entry_detail(structured_entry_id)
            if row is None:
                raise ToolInputError(f"no active entry with id {structured_entry_id}", code="not_found")
            raw, truncated = _cut(row["raw_content"], MAX_ENTRY_CHARS)
            structured = json.loads(row["structured_json"] or "{}")
            note = self._journal.execute(
                "SELECT path FROM generated_files WHERE raw_entry_id = ? AND file_type = 'markdown_note' "
                "ORDER BY created_at DESC LIMIT 1;",
                (row["raw_entry_id"],),
            ).fetchone()
            revisions = self._journal.execute(
                "SELECT COUNT(*) FROM structured_entry_revisions WHERE structured_entry_id = ?;",
                (structured_entry_id,),
            ).fetchone()[0]
            detail = {
                "structured_entry_id": row["structured_entry_id"],
                "entry_type": row["entry_type"],
                "types": entry_types(row["entry_type"], row["structured_json"]),
                "areas": entry_areas(row["structured_json"]),
                "project": row["project"],
                "summary": row["summary"],
                "tags": structured.get("tags", []),
                "confidence": row["confidence"],
                "validation_status": row["validation_status"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "raw_content": raw,
                "raw_content_truncated": truncated,
                "note_name": Path(note[0]).name if note else None,
                "revision_count": revisions,
            }
            return detail, [row["structured_entry_id"]]

        return self._run("get_entry", {"structured_entry_id": structured_entry_id}, None, produce)

    def list_entries(
        self,
        *,
        status: str | None = None,
        project: str | None = None,
        entry_type: str | None = None,
        area: str | None = None,
        since: str | None = None,
        limit: int = 20,
    ) -> dict:
        def produce() -> tuple[dict, list]:
            _check_enum(status, ValidationStatus, "status")
            _check_enum(entry_type, EntryType, "entry_type")
            area_id = self._area(area)
            if not 1 <= limit <= MAX_LIST_LIMIT:
                raise ToolInputError(f"limit must be between 1 and {MAX_LIST_LIMIT}")
            if since is not None:
                try:
                    date.fromisoformat(since)
                except ValueError as exc:
                    raise ToolInputError("since must be a date in YYYY-MM-DD format") from exc
            rows = self._entries.list_entries(
                entry_type=entry_type,
                project=project,
                area=area_id,
                validation_status=status,
                limit=MAX_LIST_LIMIT,
            )
            if since is not None:
                rows = [row for row in rows if row["created_at"][:10] >= since]
            entries = [
                {
                    "structured_entry_id": row["structured_entry_id"],
                    "entry_type": row["entry_type"],
                    "types": entry_types(row["entry_type"], row["structured_json"]),
                    "areas": entry_areas(row["structured_json"]),
                    "project": row["project"],
                    "summary": row["summary"],
                    "validation_status": row["validation_status"],
                    "created_at": row["created_at"],
                }
                for row in rows[:limit]
            ]
            return {"entries": entries}, [e["structured_entry_id"] for e in entries]

        params = {
            "status": status,
            "project": project,
            "entry_type": entry_type,
            "area": area,
            "since": since,
            "limit": limit,
        }
        return self._run("list_entries", params, None, produce)

    def report(self, kind: str, *, date: str | None = None, project: str | None = None) -> dict:
        def produce() -> tuple[dict, list]:
            if kind not in REPORT_KINDS:
                raise ToolInputError(f"kind must be one of: {', '.join(REPORT_KINDS)}")
            if kind in ("daily", "weekly") and not date:
                raise ToolInputError(f"a {kind} report needs date (YYYY-MM-DD)")
            if kind == "project" and not project:
                raise ToolInputError("a project report needs project")
            # Like 'pie report' (reports row, report_generated audit), in a file of its own because
            # private entries are left out; without PIEApp, whose constructor migrates.
            writer = self._writer
            assert writer is not None
            service = ReportService(
                EntriesRepository(writer, include_private=False),
                ReportsRepository(writer),
                self._config.reports_dir,
                self._config.local_timezone,
            )
            try:
                with writer.transaction():
                    if kind == "daily":
                        made = service.generate_daily_report(date)
                    elif kind == "weekly":
                        made = service.generate_weekly_report(date)
                    elif kind == "project":
                        made = service.generate_project_report(project)
                    elif kind == "decisions":
                        made = service.generate_decisions_report(project=project)
                    else:
                        made = service.generate_tasks_report(project=project)
                    AuditService(AuditRepository(writer)).log(
                        AuditLogCreate(
                            action=AuditAction.REPORT_GENERATED,
                            actor="mcp",
                            method=f"{kind}_report",
                            status=AuditStatus.SUCCESS,
                        )
                    )
            except ValueError as exc:
                raise ToolInputError(str(exc)) from exc
            path = Path(made.file_path)
            markdown, truncated = _cut(path.read_text(encoding="utf-8"), MAX_REPORT_CHARS)
            result = {
                "report_id": made.id,
                "kind": kind,
                "file_name": path.name,
                "markdown": markdown,
                "truncated": truncated,
            }
            return result, [made.id]

        return self._run("report", {"kind": kind, "date": date, "project": project}, None, produce)

    # --- document index ----------------------------------------------------------------

    def _index(self) -> sqlite3.Connection:
        path = self._config.index_database_path
        if not path.exists():
            raise ToolInputError("no document index yet; run 'pie index ingest' on the server", code="no_index")
        return connect_readonly(path)

    def search_docs(self, query: str, *, source: str | None = None, top_k: int = DEFAULT_TOP_K) -> dict:
        def produce() -> tuple[dict, list]:
            text = _check_query(query)
            _check_top_k(top_k)
            conn = self._index()
            try:
                result = search_docs(conn, text, top_k=top_k, source=source)
            except ValueError as exc:
                raise ToolInputError(str(exc)) from exc
            finally:
                conn.close()
            data = result.as_dict()
            data.pop("query", None)
            return data, [hit.chunk_id for hit in result.hits]

        return self._run("search_docs", {"source": source, "top_k": top_k}, query, produce)

    def get_chunk(self, chunk_id: int, *, context: int = 0) -> dict:
        def produce() -> tuple[dict, list]:
            if not 0 <= context <= MAX_CONTEXT:
                raise ToolInputError(f"context must be between 0 and {MAX_CONTEXT}")
            conn = self._index()
            try:
                found = get_chunk(conn, chunk_id, context=context)
            finally:
                conn.close()
            if found is None:
                raise ToolInputError(f"no chunk {chunk_id} in an active document", code="not_found")
            data = found.as_dict()
            data["text"], data["text_truncated"] = _cut(data["text"], MAX_CHUNK_CHARS)
            for side in ("before", "after"):
                for neighbour in data[side]:
                    neighbour["text"], _ = _cut(neighbour["text"], MAX_CHUNK_CHARS // 2)
            return data, [chunk_id]

        return self._run("get_chunk", {"chunk_id": chunk_id, "context": context}, None, produce)
