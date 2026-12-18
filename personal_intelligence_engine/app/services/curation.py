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
HUMAN_EDITABLE_FIELDS = ("entry_type", "project", "summary")

# Reasons reported when reprocessing keeps a value instead of the extractor output.
ADD_OVERRIDE = "add_override"
HUMAN_EDIT = "human_edit"
HUMAN_REVIEW = "human_review"
LEGACY_ENTRY = "legacy_entry"


def encode_overrides(project: str | None, entry_type: str | None, tags: list[str] | None) -> str:
    """Serialize add-time overrides for raw_entries.metadata_json (also when empty)."""
    payload = {OVERRIDES_KEY: {"project": project, "entry_type": entry_type, "tags": list(tags or [])}}
    return json.dumps(payload, ensure_ascii=False)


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
    tags = overrides.get("tags") or []
    return {
        "project": overrides.get("project"),
        "entry_type": overrides.get("entry_type"),
        "tags": [tag for tag in tags if isinstance(tag, str)],
    }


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
    entry_type: str | None = None,
    tags: list[str] | None = None,
) -> ExtractionResult:
    """Apply user overrides: project and entry_type replace, tags merge; confidence never changes."""
    updates: dict[str, Any] = {}
    if project is not None:
        updates["project"] = project
    if entry_type is not None:
        updates["entry_type"] = EntryType(entry_type)
    if tags:
        updates["tags"] = merge_tags(list(extraction.tags), list(tags))
    if not updates:
        return extraction
    return extraction.model_copy(update=updates)
