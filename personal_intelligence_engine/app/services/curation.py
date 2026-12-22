"""Human curation rules shared by add, retry and reprocess.

Add-time overrides (``pie add --project/--type/--tag``) are stored once, in
``raw_entries.metadata_json`` at insert time; ``raw_entries.content`` stays
immutable. Reprocessing reapplies those overrides and never replaces fields a
human edited (revisions with ``actor='user'``) or a human review decision.
"""

from __future__ import annotations

import json
from typing import Any

from personal_intelligence_engine.app.domain.schemas import ExtractionResult
from personal_intelligence_engine.app.domain.types import EntryType

OVERRIDES_KEY = "overrides"
HUMAN_EDITABLE_FIELDS = ("entry_type", "types", "areas", "project", "summary", "tags")

# Reasons reported when reprocessing keeps a value instead of the extractor output.
ADD_OVERRIDE = "add_override"
HUMAN_EDIT = "human_edit"
HUMAN_REVIEW = "human_review"
LEGACY_ENTRY = "legacy_entry"


def encode_overrides(
    project: str | None,
    types: list[str] | None,
    tags: list[str] | None,
    areas: list[str] | None = None,
) -> str:
    """Serialize add-time overrides for raw_entries.metadata_json (also when empty)."""
    overrides = {
        "project": project,
        "entry_type": types[0] if types else None,
        "types": list(types or []),
        "areas": list(areas or []),
        "tags": list(tags or []),
    }
    return json.dumps({OVERRIDES_KEY: overrides}, ensure_ascii=False)


def decode_overrides(metadata_json: str | None) -> dict[str, Any] | None:
    """Return stored overrides, or None for entries created before overrides were stored."""
    if not metadata_json:
        return None
    try:
        data = json.loads(metadata_json)
    except json.JSONDecodeError:
        return None
    overrides = data.get(OVERRIDES_KEY) if isinstance(data, dict) else None
    if not isinstance(overrides, dict):
        return None
    entry_type = overrides.get("entry_type")
    return {
        "project": overrides.get("project"),
        # Entries stored before several types existed have only entry_type.
        "types": _strings(overrides.get("types")) or ([entry_type] if entry_type else []),
        "areas": _strings(overrides.get("areas")),
        "tags": _strings(overrides.get("tags")),
    }


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def merge_tags(*tag_lists: list[str]) -> list[str]:
    """Merge tag lists, normalizing case and whitespace, keeping first-seen order."""
    seen: set[str] = set()
    merged: list[str] = []
    for tags in tag_lists:
        for tag in tags:
            normalized = tag.strip().lower()
            if normalized and normalized not in seen:
                seen.add(normalized)
                merged.append(normalized)
    return merged


def apply_overrides(
    extraction: ExtractionResult,
    *,
    project: str | None = None,
    types: list[str] | None = None,
    areas: list[str] | None = None,
    tags: list[str] | None = None,
) -> ExtractionResult:
    """Apply user overrides: project, types and areas replace, tags merge; confidence never changes."""
    updates: dict[str, Any] = {}
    if project is not None:
        updates["project"] = project
    if types:
        updates["entry_type"] = EntryType(types[0])
        updates["secondary_types"] = [EntryType(value) for value in types[1:]]
    if areas:
        updates["areas"] = list(areas)
    if tags:
        updates["tags"] = merge_tags(list(extraction.tags), list(tags))
    if not updates:
        return extraction
    return extraction.model_copy(update=updates)
