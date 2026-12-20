"""Parsers turn a source file into a normalized ParsedDocument."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ParsedDocument:
    """A document ready for chunking.

    ``text`` is the full normalized text (frontmatter included, so offsets are
    stable); indexing starts at ``body_start``. ``markdown`` enables heading-aware
    chunking. ``sections`` (heading_path, start, end), when given, replaces
    heading detection: the PDF parser uses one section per page.
    """

    text: str
    title: str
    body_start: int = 0
    markdown: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    sections: tuple[tuple[str, int, int], ...] = ()
