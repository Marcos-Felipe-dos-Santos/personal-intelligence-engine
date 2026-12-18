"""Deterministic text normalization; chunk offsets always refer to its output."""

from __future__ import annotations

import unicodedata

# Bump when normalize_text changes: stored offsets become invalid and documents
# with an older documents.norm_version must be re-chunked.
NORM_VERSION = 1


def normalize_text(text: str) -> str:
    """Drop a leading BOM, turn CRLF/CR into LF and apply Unicode NFC."""
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text)
