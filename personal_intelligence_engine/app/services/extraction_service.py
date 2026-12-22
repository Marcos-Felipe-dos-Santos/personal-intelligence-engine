"""Extraction service — orchestrates text extraction via adapters."""

from __future__ import annotations

from typing import Protocol

from personal_intelligence_engine.app.adapters.fake_extractor import FakeExtractor
from personal_intelligence_engine.app.domain.schemas import ExtractionResult
from personal_intelligence_engine.app.domain.taxonomy import MAX_AREAS
from personal_intelligence_engine.app.services.areas_service import AreasService


class Extractor(Protocol):
    """Minimal interface expected from extractor adapters."""

    def extract(self, content: str) -> ExtractionResult:
        """Extract structured data from raw text."""
        ...


class ExtractionService:
    """Runs extraction on raw text using the configured extractor.

    Currently uses FakeExtractor. The extractor can be swapped for
    a real LLM adapter in future phases by changing the constructor arg.
    """

    def __init__(self, extractor: Extractor | None = None, areas: AreasService | None = None) -> None:
        self._extractor = extractor or FakeExtractor()
        self._areas = areas

    def extract(self, content: str) -> ExtractionResult:
        """Extract structured data from raw text.

        Args:
            content: Raw text content.

        Returns:
            ExtractionResult with entry_type, summary, confidence, tags.
        """
        result = self._extractor.extract(content)
        if self._areas is None or not result.areas:
            return result
        # The AI picks from the user's list; anything else is dropped, but not silently.
        known, unknown = self._areas.split_known(result.areas)
        extra = {**result.extra, "unknown_areas": unknown} if unknown else result.extra
        return result.model_copy(update={"areas": known[:MAX_AREAS], "extra": extra})
