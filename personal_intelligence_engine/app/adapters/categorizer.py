"""What every AI backend shares: the prompt, the answer schema and the checks on the answer.

The model only proposes. The schema limits types and areas to the known ones,
and `parse_answer` turns anything doubtful into a doubt, which sends the entry
to human review, instead of trusting the confidence the model gives itself.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from personal_intelligence_engine.app.domain.errors import ExtractorError
from personal_intelligence_engine.app.domain.schemas import ExtractionResult, Provenance
from personal_intelligence_engine.app.domain.taxonomy import MAX_AREAS, MAX_PROJECT_CHARS, MAX_TYPES
from personal_intelligence_engine.app.domain.types import LOW_CONFIDENCE_THRESHOLD, EntryType
from personal_intelligence_engine.storage.fts import fold

PROMPT_VERSION = "categorize_v2"
_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "categorize_prompt.md"
MAX_TAGS = 5

DOUBT_LOW_CONFIDENCE = "low_confidence"
DOUBT_NO_AREA = "no_area"
DOUBT_NEW_PROJECT = "new_project"
DOUBT_INVALID_TYPE = "invalid_type"


@dataclass(frozen=True)
class CategorizationContext:
    """What the model may choose from."""

    areas: list[dict]  # id, name, description
    projects: list[str] = field(default_factory=list)
    today: date = field(default_factory=date.today)


ContextProvider = Callable[[], CategorizationContext]


def build_prompt(context: CategorizationContext) -> str:
    areas = "\n".join(
        f"- {area['id']}: {area['name']}" + (f" ({area['description']})" if area["description"] else "")
        for area in context.areas
    )
    return (
        _PROMPT_PATH.read_text(encoding="utf-8")
        .replace("{today}", context.today.isoformat())
        .replace("{areas}", areas or "- (nenhuma cadastrada)")
        .replace("{projects}", ", ".join(context.projects) or "nenhum ainda")
    )


def answer_schema(context: CategorizationContext) -> dict[str, Any]:
    """JSON Schema of the answer, for backends that can enforce one."""
    area_ids = [area["id"] for area in context.areas]
    areas: dict[str, Any] = {"type": "array", "maxItems": MAX_AREAS if area_ids else 0}
    areas["items"] = {"type": "string", "enum": area_ids} if area_ids else {"type": "string"}
    properties = {
        "types": {
            "type": "array",
            "items": {"type": "string", "enum": [member.value for member in EntryType]},
            "minItems": 1,
            "maxItems": MAX_TYPES,
        },
        "areas": areas,
        "project": {"type": ["string", "null"]},
        "summary": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_TAGS},
        "confidence": {"type": "number"},
    }
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def parse_answer(answer: Any, context: CategorizationContext, provenance: Provenance, *, backend: str) -> ExtractionResult:
    """Validate a model's answer. Raises ExtractorError when it cannot be used at all."""
    if not isinstance(answer, dict):
        raise ExtractorError(f"{backend} did not return the expected fields.")
    summary = answer.get("summary")
    listed = answer.get("types")
    if not isinstance(summary, str) or not summary.strip() or not isinstance(listed, list) or not listed:
        raise ExtractorError(f"{backend} returned an answer without types or summary.")

    known = {member.value for member in EntryType}
    types = [value for value in listed if value in known]
    doubts = [] if len(types) == len(listed) else [DOUBT_INVALID_TYPE]
    areas = _strings(answer.get("areas"))
    if not areas:
        doubts.append(DOUBT_NO_AREA)

    project = answer.get("project")
    project = " ".join(project.split()) if isinstance(project, str) else ""
    if len(project) > MAX_PROJECT_CHARS:  # a sentence, not a name
        project = ""
    same_name = {fold(name): name for name in context.projects}
    if project and fold(project) in same_name:
        project = same_name[fold(project)]
    elif project:
        doubts.append(DOUBT_NEW_PROJECT)

    confidence = answer.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, int | float):
        confidence = 0.0
    confidence = min(1.0, max(0.0, float(confidence)))
    if confidence < LOW_CONFIDENCE_THRESHOLD:
        doubts.append(DOUBT_LOW_CONFIDENCE)

    try:
        return ExtractionResult(
            types=types or [EntryType.GENERAL_NOTE.value],
            areas=areas,
            project=project or None,
            summary=" ".join(summary.split()),
            confidence=confidence,
            tags=[tag.strip().lower() for tag in _strings(answer.get("tags")) if tag.strip()][:MAX_TAGS],
            extra={"doubts": doubts} if doubts else {},
            provenance=provenance,
        )
    except ValidationError as exc:
        raise ExtractorError(f"{backend} returned an invalid answer ({exc.error_count()} problems).") from exc


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []
