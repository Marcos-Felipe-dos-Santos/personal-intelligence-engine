"""Plain-text parser and byte decoding shared by text-based formats."""

from __future__ import annotations

from pathlib import PurePath

from personal_intelligence_engine.index.normalize import normalize_text
from personal_intelligence_engine.index.parsers import ParsedDocument


def decode_bytes(data: bytes) -> tuple[str, str]:
    """Decode file bytes: UTF-8 first, then Windows-1252, then Latin-1 (never fails).

    Returns the decoded text and the encoding used, recorded in document meta.
    """
    for encoding in ("utf-8", "cp1252"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def parse_text(raw: str, *, filename: str) -> ParsedDocument:
    """Parse plain text: title is the file name without extension."""
    return ParsedDocument(text=normalize_text(raw), title=PurePath(filename).stem)
