"""The document index database (index.db): derived data, rebuildable from sources."""

from __future__ import annotations

from pathlib import Path

from personal_intelligence_engine.storage.sqlite import OnConnect, SQLiteDatabase

INDEX_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
INDEX_DB_FILENAME = "index.db"


def open_index_database(db_path: Path, *, on_connect: OnConnect | None = None) -> SQLiteDatabase:
    """Return a read-write handle on index.db; call run_migrations() before use."""
    return SQLiteDatabase(db_path, INDEX_MIGRATIONS_DIR, on_connect=on_connect)
