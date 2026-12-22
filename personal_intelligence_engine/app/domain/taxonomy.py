"""Types and life areas of an entry, read from its stored payload.

An entry has one to MAX_TYPES types (the first is the main one, mirrored in
structured_entries.entry_type) and up to MAX_AREAS areas. Entries stored
before this existed have neither list: they count as a single type.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from personal_intelligence_engine.app.domain.types import EntryType

MAX_TYPES = 3
MAX_AREAS = 3
MAX_PROJECT_CHARS = 80


def payload_of(structured_json: str | None) -> dict[str, Any]:
    """The stored payload as a dict; empty when missing or malformed."""
    try:
        payload = json.loads(structured_json or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def distinct_types(main: EntryType, others: Iterable[EntryType]) -> list[EntryType]:
    """The main type followed by the other distinct ones, at most MAX_TYPES."""
    return list(dict.fromkeys([main, *others]))[:MAX_TYPES]


def entry_types(entry_type: str | EntryType, structured_json: str | None) -> list[str]:
    """All types of a stored entry, main type first."""
    main = EntryType(entry_type)
    stored = payload_of(structured_json).get("types")
    known = {member.value for member in EntryType}
    others = [EntryType(t) for t in stored if t in known] if isinstance(stored, list) else []
    return [t.value for t in distinct_types(main, others)]


def entry_areas(structured_json: str | None) -> list[str]:
    """Area ids of a stored entry."""
    stored = payload_of(structured_json).get("areas")
    return [str(area) for area in stored][:MAX_AREAS] if isinstance(stored, list) else []


def entry_doubts(structured_json: str | None) -> list[str]:
    """What the AI was unsure about when it categorized a stored entry."""
    extra = payload_of(structured_json).get("extra")
    stored = extra.get("doubts") if isinstance(extra, dict) else None
    return [str(doubt) for doubt in stored] if isinstance(stored, list) else []


def entry_tags(structured_json: str | None) -> list[str]:
    """Tags of a stored entry."""
    stored = payload_of(structured_json).get("tags")
    return [str(tag) for tag in stored] if isinstance(stored, list) else []
