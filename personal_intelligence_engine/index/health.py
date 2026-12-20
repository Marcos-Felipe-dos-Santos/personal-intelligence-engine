"""Read-only health report for index.db, and repair of its full-text index."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from personal_intelligence_engine.storage.sqlite import SQLiteDatabase


@dataclass
class IndexHealth:
    applied_migrations: int
    pending_migrations: int
    sources: int = 0
    documents_by_status: dict[str, int] = field(default_factory=dict)
    chunks: int = 0
    last_run: dict | None = None
    fts_ok: bool | None = None
    fts_error: str | None = None
    fts_busy: str | None = None  # the check could not run (e.g. database locked)


def check_fts(conn: sqlite3.Connection) -> str | None:
    """Return None when chunks_fts matches the chunks table, else the error SQLite reports.

    `integrity-check` with rank 1 also compares an external-content index with
    its content table. It writes nothing but needs a writable connection.
    sqlite3.OperationalError (for example "database is locked" while an ingest
    holds the write lock) is raised, not reported as a broken index.
    """
    try:
        conn.execute("INSERT INTO chunks_fts (chunks_fts, rank) VALUES ('integrity-check', 1);")
    except sqlite3.OperationalError:
        raise
    except sqlite3.DatabaseError as exc:
        return str(exc)
    return None


def index_health(db: SQLiteDatabase) -> IndexHealth:
    """Describe an existing index.db without applying migrations."""
    applied = db.applied_migrations()
    pending = db.pending_migrations()
    health = IndexHealth(applied_migrations=len(applied), pending_migrations=len(pending))
    if not applied:
        return health
    health.sources = db.fetchone("SELECT COUNT(*) AS n FROM sources;")["n"]
    health.documents_by_status = {
        row["status"]: row["n"] for row in db.fetchall("SELECT status, COUNT(*) AS n FROM documents GROUP BY status;")
    }
    health.chunks = db.fetchone("SELECT COUNT(*) AS n FROM chunks;")["n"]
    last = db.fetchone(
        """
        SELECT r.started_at, r.finished_at, r.status, r.error, s.name AS source
        FROM ingest_runs r LEFT JOIN sources s ON s.id = r.source_id
        ORDER BY r.id DESC LIMIT 1;
        """
    )
    health.last_run = dict(last) if last is not None else None
    try:
        health.fts_error = check_fts(db.connection)
    except sqlite3.OperationalError as exc:
        health.fts_busy = str(exc)
        return health
    health.fts_ok = health.fts_error is None
    return health


def rebuild_fts(db: SQLiteDatabase) -> int:
    """Rebuild chunks_fts from the chunks table; return the number of chunks indexed."""
    with db.transaction():
        db.execute("INSERT INTO chunks_fts (chunks_fts) VALUES ('rebuild');")
    return db.fetchone("SELECT COUNT(*) AS n FROM chunks;")["n"]
