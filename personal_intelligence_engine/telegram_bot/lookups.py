"""Read-only commands: /hoje, /buscar and /pendentes. Private entries are counted, never shown."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from personal_intelligence_engine.app.main import PIEApp
from personal_intelligence_engine.app.repositories.entries_repository import EntriesRepository
from personal_intelligence_engine.telegram_bot import keyboards, texts
from personal_intelligence_engine.telegram_bot.api import Keyboard
from personal_intelligence_engine.telegram_bot.corrections import area_names

_MAX_LISTED = 15
_MAX_FOUND = 8
_MAX_PENDING = 5
_SCAN = 300

Reply = tuple[str, Keyboard | None]


class Lookups:
    def __init__(self, app: PIEApp) -> None:
        self._app = app
        self._visible = EntriesRepository(app.db, include_private=False)

    def answer(self, text: str) -> list[Reply]:
        """The messages that answer a command; anything unknown gets the help."""
        command, _, argument = text.partition(" ")
        match command.split("@")[0].lower():
            case "/hoje":
                return [self._today()]
            case "/buscar":
                return [self._search(argument.strip())]
            case "/pendentes":
                return self._pending()
            case _:
                return [(texts.HELP, None)]

    def _today(self) -> Reply:
        zone = ZoneInfo(self._app.config.local_timezone)
        today = datetime.now(zone).date()

        def is_today(row: dict) -> bool:
            created = datetime.fromisoformat(row["created_at"])
            return (created if created.tzinfo else created.replace(tzinfo=UTC)).astimezone(zone).date() == today

        visible = [row for row in self._visible.list_entries(limit=_SCAN) if is_today(row)]
        total = sum(is_today(row) for row in self._app.entries_repo.list_entries(limit=_SCAN))
        return self._listing("Hoje", visible, total - len(visible), _MAX_LISTED), None

    def _search(self, query: str) -> Reply:
        if not query:
            return texts.ASK_QUERY, None
        visible = self._visible.search_entries(query, limit=50)
        total = len(self._app.entries_repo.search_entries(query, limit=50))
        return self._listing(f"Busca: {query}", visible, max(0, total - len(visible)), _MAX_FOUND), None

    def _pending(self) -> list[Reply]:
        """Each entry waiting for review as its own message, with buttons to settle it."""
        names = area_names(self._app)
        entries = [self._app.entry_for_raw(row["raw_entry_id"]) for row in self._app.list_review_entries()]
        shown = [entry for entry in entries if entry is not None and not entry["private"]]
        hidden = len(entries) - len(shown)
        if not shown:
            return [("Nada para revisar." + texts.hidden(hidden), None)]
        replies: list[Reply] = [(texts.filed(e, names), keyboards.entry(e)) for e in shown[:_MAX_PENDING]]
        left = len(shown) - len(replies)
        if left or hidden:
            more = f"Ainda há {left} para revisar; mande /pendentes de novo depois destas." if left else ""
            replies.append(((more + texts.hidden(hidden)).strip(), None))
        return replies

    def _listing(self, title: str, rows: list[dict], hidden: int, limit: int) -> str:
        if not rows:
            return f"{title}\nNada encontrado." + texts.hidden(hidden)
        names = area_names(self._app)
        lines = [texts.line(self._app._format_entry_row(row), names) for row in rows[:limit]]
        if len(rows) > limit:
            lines.append(f"… e mais {len(rows) - limit}.")
        return "\n".join([title, *lines]) + texts.hidden(hidden)
