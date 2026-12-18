"""Write transactions must take the SQLite write lock when they begin."""

import sqlite3

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.repositories.database import Database


@pytest.mark.xfail(strict=True, reason="transaction() uses a deferred BEGIN")
def test_transaction_takes_write_lock_at_begin(tmp_path):
    db = Database(Config(database_path=tmp_path / "pie.db"))
    db.run_migrations()
    other = sqlite3.connect(tmp_path / "pie.db", timeout=0)
    try:
        # A deferred BEGIN holds no lock yet, so another writer could slip in
        # and make the later write fail with SQLITE_BUSY without waiting.
        with db.transaction(), pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("BEGIN IMMEDIATE;")
    finally:
        other.close()
        db.close()
