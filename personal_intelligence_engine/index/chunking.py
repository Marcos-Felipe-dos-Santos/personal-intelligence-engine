"""Split a ParsedDocument into chunks with exact character offsets.

Every chunk is a contiguous slice of the normalized text:
``chunk.text == doc.text[chunk.char_start:chunk.char_end]``.

Strategy (docs/plans/rag-homelab.md, section d):

1. Markdown is split into sections at ATX headings (``#`` .. ``######``),
   ignoring headings inside fenced code blocks; ``heading_path`` is the chain
   of enclosing headings ("H1 > H2"). Sections with no body are skipped.
2. Each section is split into blocks at blank lines; blocks larger than the
   limit are split into sentences, and sentences larger than the limit into
   fixed-size character windows.
3. Units are packed greedily up to TARGET_TOKENS (never above MAX_TOKENS).
   Only when a section needs more than one chunk does the next chunk repeat
   the trailing units of the previous one, up to OVERLAP_TOKENS.

Token counts are estimated (``ceil(chars / 3.2)``), a conservative figure for
Portuguese with the XLM-R tokenizer used by multilingual-e5; the e5 limit is
512 tokens including the "passage: " prefix and special tokens.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from personal_intelligence_engine.index.parsers import ParsedDocument

TARGET_TOKENS = 350
MAX_TOKENS = 480
OVERLAP_TOKENS = 50
CHARS_PER_TOKEN = 3.2

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(```|~~~)")
_BLANK_LINES_RE = re.compile(r"\n[ \t]*\n")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    text: str
    heading_path: str
    char_start: int
    char_end: int
    token_estimate: int
    hash: str


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN))


def chunk_document(doc: ParsedDocument) -> list[Chunk]:
    if doc.sections:
        sections = list(doc.sections)
    elif doc.markdown:
        sections = _markdown_sections(doc)
    else:
        sections = [("", doc.body_start, len(doc.text))]
    spans: list[tuple[str, int, int]] = []
    for heading_path, start, end in sections:
        units = _units(doc.text, start, end)
        spans.extend((heading_path, a, b) for a, b in _pack(doc.text, units))

    chunks = []
    for ordinal, (heading_path, start, end) in enumerate(spans):
        text = doc.text[start:end]
        chunks.append(
            Chunk(
                ordinal=ordinal,
                text=text,
                heading_path=heading_path,
                char_start=start,
                char_end=end,
                token_estimate=estimate_tokens(text),
                hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            )
        )
    return chunks


def _markdown_sections(doc: ParsedDocument) -> list[tuple[str, int, int]]:
    """Return (heading_path, body_start, body_end) for each section with a body."""
    text = doc.text
    headings: list[tuple[int, str, int, int]] = []  # level, title, line_start, line_end
    in_fence = False
    pos = doc.body_start
    for line in text[doc.body_start :].split("\n"):
        line_start, line_end = pos, pos + len(line)
        pos = line_end + 1
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_RE.match(line)
        if match:
            headings.append((len(match.group(1)), match.group(2).strip(), line_start, line_end))

    sections: list[tuple[str, int, int]] = []
    stack: list[tuple[int, str]] = []
    # Text before the first heading belongs to an untitled section.
    first_start = headings[0][2] if headings else len(text)
    sections.append(("", doc.body_start, first_start))
    for index, (level, title, _line_start, line_end) in enumerate(headings):
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        body_end = headings[index + 1][2] if index + 1 < len(headings) else len(text)
        sections.append((" > ".join(t for _, t in stack), line_end, body_end))
    return [(path, start, end) for path, start, end in sections if text[start:end].strip()]


def _units(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Split [start, end) into trimmed blocks, sentences or windows that fit MAX_TOKENS."""
    units: list[tuple[int, int]] = []
    for block in _split(text, start, end, _BLANK_LINES_RE):
        if estimate_tokens(text[block[0] : block[1]]) <= MAX_TOKENS:
            units.append(block)
            continue
        for sentence in _split(text, block[0], block[1], _SENTENCE_END_RE):
            if estimate_tokens(text[sentence[0] : sentence[1]]) <= MAX_TOKENS:
                units.append(sentence)
            else:
                units.extend(_windows(text, sentence[0], sentence[1]))
    return units


def _split(text: str, start: int, end: int, separator: re.Pattern[str]) -> list[tuple[int, int]]:
    pieces: list[tuple[int, int]] = []
    cursor = start
    for match in separator.finditer(text, start, end):
        pieces.append((cursor, match.start()))
        cursor = match.end()
    pieces.append((cursor, end))
    return [trimmed for piece in pieces if (trimmed := _trim(text, *piece)) is not None]


def _trim(text: str, start: int, end: int) -> tuple[int, int] | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if end > start else None


def _windows(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Cut an oversized sentence into windows of MAX_TOKENS, preferring whitespace."""
    size = int(MAX_TOKENS * CHARS_PER_TOKEN)
    windows: list[tuple[int, int]] = []
    cursor = start
    while cursor < end:
        stop = min(cursor + size, end)
        if stop < end:
            space = text.rfind(" ", cursor + size // 2, stop)
            if space > cursor:
                stop = space
        piece = _trim(text, cursor, stop)
        if piece is not None:
            windows.append(piece)
        cursor = stop
    return windows


def _pack(text: str, units: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Greedily join units into spans up to TARGET_TOKENS, with overlap between spans."""
    spans: list[tuple[int, int]] = []
    current: list[tuple[int, int]] = []
    index = 0
    while index < len(units):
        unit = units[index]
        if current:
            candidate = text[current[0][0] : unit[1]]
            if estimate_tokens(candidate) > TARGET_TOKENS:
                spans.append((current[0][0], current[-1][1]))
                current = _overlap(text, current, unit)
                continue
        current.append(unit)
        index += 1
    if current:
        spans.append((current[0][0], current[-1][1]))
    return spans


def _overlap(text: str, previous: list[tuple[int, int]], next_unit: tuple[int, int]) -> list[tuple[int, int]]:
    """Trailing units of the previous span to repeat, keeping the next span under MAX_TOKENS."""
    kept: list[tuple[int, int]] = []
    for unit in reversed(previous[1:]):  # never repeat the whole previous span
        if estimate_tokens(text[unit[0] : (kept[-1][1] if kept else unit[1])]) > OVERLAP_TOKENS:
            break
        if estimate_tokens(text[unit[0] : next_unit[1]]) > TARGET_TOKENS:
            break
        kept.insert(0, unit)
    return kept
