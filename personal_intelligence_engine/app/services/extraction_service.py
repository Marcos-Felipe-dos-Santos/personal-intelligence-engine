"""Extraction service: runs the configured extractor and decides who may see the text."""

from __future__ import annotations

from typing import Protocol

from personal_intelligence_engine.app.adapters.fake_extractor import FakeExtractor
from personal_intelligence_engine.app.domain.errors import ExtractorError
from personal_intelligence_engine.app.domain.schemas import ExtractionResult, Provenance
from personal_intelligence_engine.app.domain.taxonomy import MAX_AREAS
from personal_intelligence_engine.app.services.areas_service import AreasService
from personal_intelligence_engine.app.services.curation import is_private_text


class Extractor(Protocol):
    """Minimal interface expected from extractor adapters.

    Adapters also say who they are with `method`, `model_name`, `prompt_version`
    and `remote` (whether the text leaves this machine).
    """

    def extract(self, content: str) -> ExtractionResult:
        """Extract structured data from raw text."""
        ...


def provenance_of(extractor: Extractor) -> Provenance:
    """Who answers when this extractor is used, for the audit log."""
    return Provenance(
        method=getattr(extractor, "method", type(extractor).__name__),
        model_name=getattr(extractor, "model_name", None),
        prompt_version=getattr(extractor, "prompt_version", None),
    )


class ExtractorChain:
    """Tries each extractor in order until one answers."""

    def __init__(self, extractors: list[Extractor]) -> None:
        self.extractors = extractors
        self.method = ",".join(provenance_of(extractor).method for extractor in extractors)

    def extract(self, content: str) -> ExtractionResult:
        failures: list[ExtractorError] = []
        for extractor in self.extractors:
            try:
                result = extractor.extract(content)
            except ExtractorError as exc:
                failures.append(exc)
                continue
            if result.provenance is None:
                result = result.model_copy(update={"provenance": provenance_of(extractor)})
            return result
        raise ExtractorError(" | ".join(str(exc) for exc in failures)) from failures[-1]


class ExtractionService:
    """The only way text reaches an extractor, so the privacy rule lives here."""

    def __init__(self, extractor: Extractor | None = None, areas: AreasService | None = None) -> None:
        self._extractor = extractor or FakeExtractor()
        self._areas = areas

    def provenance(self) -> Provenance:
        """The configured extractor (or chain), for failures where nobody answered."""
        return provenance_of(self._extractor)

    def extract(self, content: str, *, private: bool = False) -> ExtractionResult:
        """Extract structured data from raw text.

        Private text never goes to a remote extractor. Without a local one it is
        classified by keywords, whose low confidence sends it to review.
        """
        extractor = self._extractor
        if private or is_private_text(content):
            extractor = self._local_only(extractor)
        result = extractor.extract(content)
        if result.provenance is None:
            result = result.model_copy(update={"provenance": provenance_of(extractor)})
        if self._areas is None or not result.areas:
            return result
        # The AI picks from the user's list; anything else is dropped, but not silently.
        known, unknown = self._areas.split_known(result.areas)
        extra = {**result.extra, "unknown_areas": unknown} if unknown else result.extra
        return result.model_copy(update={"areas": known[:MAX_AREAS], "extra": extra})

    @staticmethod
    def _local_only(extractor: Extractor) -> Extractor:
        backends = extractor.extractors if isinstance(extractor, ExtractorChain) else [extractor]
        # An extractor that does not say where it runs is treated as remote.
        local = [backend for backend in backends if not getattr(backend, "remote", True)]
        if not local:
            return FakeExtractor()
        return local[0] if len(local) == 1 else ExtractorChain(local)
