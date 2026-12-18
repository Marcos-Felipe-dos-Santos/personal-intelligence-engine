"""Storage layer: SQLite access that does not depend on the journal's Config."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.repositories.database import Database

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MIGRATIONS = Config().migrations_dir


@pytest.mark.xfail(strict=True, reason="storage package does not exist yet")
def test_readonly_connect_does_not_create_file(tmp_path):
    from personal_intelligence_engine.storage.sqlite import connect_readonly

    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        connect_readonly(missing)
    assert not missing.exists()


@pytest.mark.xfail(strict=True, reason="storage package does not exist yet")
def test_readonly_connection_reads_wal_database_and_rejects_writes(tmp_path):
    from personal_intelligence_engine.storage.sqlite import connect_readonly

    db = Database(Config(database_path=tmp_path / "pie.db"))
    db.run_migrations()
    db.close()

    conn = connect_readonly(tmp_path / "pie.db")
    try:
        versions = [row["version"] for row in conn.execute("SELECT version FROM schema_migrations;")]
        assert versions
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("INSERT INTO schema_migrations (version) VALUES ('999_x');")
    finally:
        conn.close()


@pytest.mark.xfail(strict=True, reason="storage package does not exist yet")
def test_sqlite_database_uses_explicit_paths(tmp_path):
    from personal_intelligence_engine.storage.sqlite import SQLiteDatabase

    db = SQLiteDatabase(tmp_path / "index.db", _MIGRATIONS)
    db.run_migrations()
    assert db.pending_migrations() == []
    db.close()
    assert (tmp_path / "index.db").exists()


@pytest.mark.xfail(strict=True, reason="storage package does not exist yet")
def test_on_connect_hook_runs_once_before_use(tmp_path):
    from personal_intelligence_engine.storage.sqlite import SQLiteDatabase

    calls = []
    db = SQLiteDatabase(tmp_path / "index.db", _MIGRATIONS, on_connect=calls.append)
    db.execute("SELECT 1;")
    db.execute("SELECT 2;")
    db.close()

    assert len(calls) == 1
    assert isinstance(calls[0], sqlite3.Connection)


@pytest.mark.xfail(strict=True, reason="storage package does not exist yet")
def test_storage_does_not_import_the_journal_app():
    code = (
        "import sys, personal_intelligence_engine.storage.sqlite; "
        "print(sorted(m for m in sys.modules if m.startswith('personal_intelligence_engine.app')))"
    )
    env = {**os.environ, "PYTHON_DOTENV_DISABLED": "1", "PYTHONPATH": str(_REPO_ROOT)}
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    assert completed.stdout.strip() == "[]"


def test_database_from_config_keeps_working(tmp_path):
    db = Database(Config(database_path=tmp_path / "pie.db"))
    db.run_migrations()
    assert db.pending_migrations() == []
    db.close()
