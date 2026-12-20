"""PDF parser: the text layer of each page, one section per page ("p. N").

Needs the optional `pdf` extra (pypdf). Offsets in chunks refer to the
extracted, normalized text, so an evidence span is "page N, characters a-b of
the extracted text"; the page is in heading_path.
"""

from __future__ import annotations

from pathlib import PurePath

from personal_intelligence_engine.index.normalize import normalize_text
from personal_intelligence_engine.index.parsers import ParsedDocument

PAGE_SEPARATOR = "\n\n"


class UnindexableDocumentError(Exception):
    """The file is fine but has nothing to index yet (no parser installed, no text layer, encrypted)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class DocumentParseError(Exception):
    """The file could not be parsed (corrupt or unsupported)."""


def parse_pdf(data: bytes, *, filename: str) -> ParsedDocument:
    try:
        from io import BytesIO

        from pypdf import PdfReader
    except ImportError as exc:
        raise UnindexableDocumentError(
            "missing_parser", "install the 'pdf' extra (pypdf) to index PDFs"
        ) from exc

    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise UnindexableDocumentError("encrypted", "the PDF is encrypted")
        pages = [page.extract_text() or "" for page in reader.pages]
        info_title = (reader.metadata.title if reader.metadata else None) or ""
    except UnindexableDocumentError:
        raise
    except Exception as exc:  # pypdf raises many types for malformed files; recorded per document
        raise DocumentParseError(f"{type(exc).__name__}: {exc}") from exc

    parts: list[str] = []
    sections: list[tuple[str, int, int]] = []
    position = 0
    for number, raw in enumerate(pages, start=1):
        text = normalize_text(raw).strip()
        if not text:
            continue
        if parts:
            position += len(PAGE_SEPARATOR)
        sections.append((f"p. {number}", position, position + len(text)))
        parts.append(text)
        position += len(text)
    if not sections:
        raise UnindexableDocumentError("no_text", "no text layer (scanned PDF? OCR it first)")

    title = info_title.strip() or PurePath(filename).stem
    return ParsedDocument(
        text=PAGE_SEPARATOR.join(parts),
        title=title,
        meta={"pages": len(pages), "pages_with_text": len(sections)},
        sections=tuple(sections),
    )
