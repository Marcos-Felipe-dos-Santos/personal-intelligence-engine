"""Life areas: the user's own fixed list, which the AI picks from but never extends."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime

from personal_intelligence_engine.app.domain.schemas import AuditLogCreate
from personal_intelligence_engine.app.domain.types import AuditAction, AuditStatus
from personal_intelligence_engine.app.repositories.audit_repository import AuditRepository
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.repositories.entries_repository import EntriesRepository
from personal_intelligence_engine.app.services.audit_service import AuditService
from personal_intelligence_engine.storage.fts import fold

MAX_ID_CHARS = 16  # ids travel in chat buttons, which have little room


def area_id(name: str) -> str:
    """A short, stable, accent-free id for an area name."""
    return re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")[:MAX_ID_CHARS].strip("-")


class AreasService:
    """Lists, edits and resolves areas. Every change is audited."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def list(self, *, include_archived: bool = False) -> list[dict]:
        where = "" if include_archived else "WHERE active = 1"
        rows = self._db.fetchall(f"SELECT id, name, description, active FROM areas {where} ORDER BY rowid;")
        return [dict(row) for row in rows]

    def split_known(self, names: Iterable[str]) -> tuple[list[str], list[str]]:
        """Split area ids or names into (ids of active areas, unknown values), without duplicates."""
        known: list[str] = []
        unknown: list[str] = []
        values = [value for name in names if (value := " ".join(name.split()))]
        if not values:
            return known, unknown
        by_key = {fold(area[key]): area["id"] for area in self.list() for key in ("name", "id")}
        for value in values:
            found = by_key.get(fold(value))
            target, item = (known, found) if found is not None else (unknown, value)
            if item not in target:
                target.append(item)
        return known, unknown

    def require(self, names: Iterable[str]) -> list[str]:
        """Resolve areas chosen by the user; an unknown one is an error."""
        known, unknown = self.split_known(names)
        if unknown:
            raise ValueError(
                f"Unknown area(s): {', '.join(unknown)}. Known: {', '.join(a['id'] for a in self.list())}. "
                "Use 'pie areas add' to create one."
            )
        return known

    def resolve(self, name: str) -> str:
        """The id of one area given by id or name."""
        found = self.require([name])
        if not found:
            raise ValueError("The area must not be empty.")
        return found[0]

    def add(self, name: str, description: str = "") -> dict:
        """Create an area, or bring back an archived one with the same name."""
        clean, new_id = self._check_name(name)
        archived = self._db.fetchone("SELECT id FROM areas WHERE id = ? AND active = 0;", (new_id,))
        with self._db.transaction():
            if archived is not None:
                self._db.execute(
                    "UPDATE areas SET active = 1, name = ?, updated_at = ? WHERE id = ?;", (clean, self._now(), new_id)
                )
            else:
                self._db.execute(
                    "INSERT INTO areas (id, name, description) VALUES (?, ?, ?);", (new_id, clean, description.strip())
                )
            self._audit(f"add:{new_id}")
        return self._get(new_id)

    def rename(self, current: str, name: str) -> dict:
        """Change the name of an area; its id and the entries that use it stay the same."""
        found = self.resolve(current)
        clean, _ = self._check_name(name, renaming=found)
        with self._db.transaction():
            self._db.execute("UPDATE areas SET name = ?, updated_at = ? WHERE id = ?;", (clean, self._now(), found))
            EntriesRepository(self._db).rebuild_search_index()  # area names are searchable
            self._audit(f"rename:{found}")
        return self._get(found)

    def archive(self, current: str) -> dict:
        """Stop offering an area; entries that already have it keep it."""
        found = self.resolve(current)
        with self._db.transaction():
            self._db.execute("UPDATE areas SET active = 0, updated_at = ? WHERE id = ?;", (self._now(), found))
            self._audit(f"archive:{found}")
        return self._get(found)

    def _check_name(self, name: str, *, renaming: str | None = None) -> tuple[str, str]:
        clean = " ".join(name.split())
        new_id = area_id(clean)
        if not new_id:
            raise ValueError("The area name needs at least one letter or digit.")
        for area in self.list():
            if area["id"] != renaming and (area["id"] == new_id or fold(area["name"]) == fold(clean)):
                raise ValueError(f"There is already an area like that: {area['id']} ({area['name']}).")
            if renaming is None and area["id"] != new_id and area_id(area["name"]) == new_id:
                raise ValueError(f"There is already an area like that: {area['id']} ({area['name']}).")
        return clean, new_id

    def _get(self, found: str) -> dict:
        row = self._db.fetchone("SELECT id, name, description, active FROM areas WHERE id = ?;", (found,))
        assert row is not None
        return dict(row)

    def _audit(self, method: str) -> None:
        AuditService(AuditRepository(self._db)).log(
            AuditLogCreate(action=AuditAction.AREA_CHANGED, actor="user", method=method, status=AuditStatus.SUCCESS)
        )

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()
