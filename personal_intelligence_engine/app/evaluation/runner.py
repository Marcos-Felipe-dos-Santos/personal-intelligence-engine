"""Local runner for synthetic extraction quality evaluation."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

from personal_intelligence_engine.app.evaluation.scoring import f1, labels, score_extraction


class EvaluationExtractor(Protocol):
    """Minimal extractor contract needed by the evaluation runner."""

    def extract(self, content: str) -> Any:
        """Extract structured data from raw text."""


@dataclass(frozen=True)
class ExtractionEvaluationResult:
    """Per-fixture extraction evaluation result."""

    fixture_id: str
    expected_entry_type: str
    actual_entry_type: str
    total_score: float
    field_scores: dict[str, float]
    passed: bool
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "fixture_id": self.fixture_id,
            "expected_entry_type": self.expected_entry_type,
            "actual_entry_type": self.actual_entry_type,
            "total_score": self.total_score,
            "field_scores": self.field_scores,
            "passed": self.passed,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class ExtractionEvaluationRun:
    """Structured result for an extraction evaluation run."""

    backend: str
    fixture_count: int
    average_score: float
    passed_count: int
    results: list[ExtractionEvaluationResult]
    # Micro F1 over all cases, for fixtures that list types and areas.
    label_f1: dict[str, float] = field(default_factory=dict)
    seconds_per_case: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "backend": self.backend,
            "fixture_count": self.fixture_count,
            "average_score": self.average_score,
            "passed_count": self.passed_count,
            "label_f1": self.label_f1,
            "seconds_per_case": self.seconds_per_case,
            "results": [result.to_dict() for result in self.results],
        }


def load_extraction_quality_cases(fixtures_path: str | Path) -> list[dict[str, Any]]:
    """Load synthetic extraction quality fixtures from JSON."""
    path = Path(fixtures_path)
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate_extractor(
    extractor: EvaluationExtractor,
    fixtures_path: str | Path,
    *,
    backend: str = "custom",
    workers: int = 1,
) -> ExtractionEvaluationRun:
    """Run synthetic fixtures against an extractor and score the outputs."""
    cases = load_extraction_quality_cases(fixtures_path)
    return evaluate_cases(extractor, cases, backend=backend, workers=workers)


def evaluate_cases(
    extractor: EvaluationExtractor,
    cases: list[dict[str, Any]],
    *,
    backend: str = "custom",
    workers: int = 1,
) -> ExtractionEvaluationRun:
    """Run in-memory synthetic cases against an extractor and score the outputs."""
    results: list[ExtractionEvaluationResult] = []
    counts = {"types": [0, 0, 0], "areas": [0, 0, 0]}  # hits, extra, missing
    started = time.perf_counter()
    if workers > 1:
        with ThreadPoolExecutor(workers) as pool:
            answers = list(pool.map(lambda case: extractor.extract(case["input_text"]), cases))
    else:
        answers = [extractor.extract(case["input_text"]) for case in cases]
    elapsed = time.perf_counter() - started

    for case, actual in zip(cases, answers, strict=True):
        expected = case["expected"]
        score = score_extraction(expected, actual)
        actual_data = _as_mapping(actual)
        for name, tally in counts.items():
            if name in expected:
                wanted, got = labels(expected, name), labels(actual_data, name)
                for index, amount in enumerate((len(wanted & got), len(got - wanted), len(wanted - got))):
                    tally[index] += amount

        results.append(
            ExtractionEvaluationResult(
                fixture_id=case["id"],
                expected_entry_type=str(expected.get("entry_type") or ", ".join(expected["types"])),
                actual_entry_type=_actual_types(actual_data, several="types" in expected),
                total_score=score.total_score,
                field_scores=score.field_scores,
                passed=score.passed,
                notes=score.notes,
            )
        )

    average_score = 0.0
    if results:
        average_score = round(sum(result.total_score for result in results) / len(results), 4)

    return ExtractionEvaluationRun(
        backend=backend,
        fixture_count=len(results),
        average_score=average_score,
        passed_count=sum(1 for result in results if result.passed),
        results=results,
        label_f1={name: f1(*tally) for name, tally in counts.items() if any(name in c["expected"] for c in cases)},
        seconds_per_case=round(elapsed * workers / len(cases), 3) if cases else 0.0,
    )


def _actual_types(actual: dict[str, Any], *, several: bool) -> str:
    if several:
        return ", ".join(_normalize_entry_type(value) for value in actual.get("types") or [])
    return _normalize_entry_type(actual.get("entry_type"))


def _as_mapping(actual: dict[str, Any] | Any) -> dict[str, Any]:
    if isinstance(actual, dict):
        return actual

    return {
        "entry_type": getattr(actual, "entry_type", None),
        "project": getattr(actual, "project", None),
        "summary": getattr(actual, "summary", None),
        "confidence": getattr(actual, "confidence", None),
        "tags": getattr(actual, "tags", []),
        "types": getattr(actual, "types", []),
        "areas": getattr(actual, "areas", []),
    }


def _normalize_entry_type(value: Any) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    if value is None:
        return ""
    return str(value)
