"""SQLite database for the PIE journal.

The SQLite logic lives in personal_intelligence_engine.storage.sqlite; this
class binds it to the journal Config so existing callers keep using
``Database(config)``. Services MUST NOT import sqlite3 directly — they use
repositories instead.
"""

from __future__ import annotations

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.storage.sqlite import OnConnect, SQLiteDatabase


class Database(SQLiteDatabase):
    """The journal database (pie.db), configured from Config."""

    def __init__(self, config: Config, *, on_connect: OnConnect | None = None) -> None:
        super().__init__(config.database_path, config.migrations_dir, on_connect=on_connect)
        self._config = config
