"""Markdown parser with Obsidian-style frontmatter and wikilinks.

Frontmatter is read with a small YAML-subset parser (``key: value``, inline
``[a, b]`` lists and ``- item`` block lists) to keep the core free of a YAML
dependency. It stays in the normalized text, so offsets are stable, but
indexing starts after it (``body_start``). Wikilinks stay verbatim in the text
(the FTS tokenizer splits on ``[``, ``]`` and ``|``); their targets go to
``meta["links"]``.
"""

from __future__ import annotations

import re
from pathlib import PurePath
from typing import Any

from personal_intelligence_engine.index.normalize import normalize_text
from personal_intelligence_engine.index.parsers import ParsedDocument

_FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#\n]+)(?:#[^\]|\n]*)?(?:\|[^\]\n]*)?\]\]")
_H1_RE = re.compile(r"^#[ \t]+(.+?)[ \t#]*$", re.MULTILINE)


def parse_markdown(raw: str, *, filename: str) -> ParsedDocument:
    text = normalize_text(raw)
    meta: dict[str, Any] = {}
    body_start = 0

    match = _FRONTMATTER_RE.match(text)
    if match:
        meta.update(_parse_frontmatter(match.group(1)))
        body_start = match.end()

    links = _unique(target.strip() for target in _WIKILINK_RE.findall(text, body_start))
    if links:
        meta["links"] = links

    title = meta.get("title") if isinstance(meta.get("title"), str) and meta.get("title") else None
    if title is None:
        heading = _H1_RE.search(text, body_start)
        title = heading.group(1).strip() if heading else PurePath(filename).stem

    return ParsedDocument(text=text, title=title, body_start=body_start, markdown=True, meta=meta)


def _parse_frontmatter(block: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    current_list: list[str] | None = None
    for line in block.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list is not None:
            current_list.append(_unquote(stripped[2:].strip()))
            continue
        key, sep, value = line.partition(":")
        if not sep or line[:1].isspace():
            current_list = None
            continue
        key = key.strip()
        value = value.strip()
        if not value:
            current_list = []
            result[key] = current_list
        elif value.startswith("[") and value.endswith("]"):
            result[key] = [_unquote(item.strip()) for item in value[1:-1].split(",") if item.strip()]
            current_list = None
        else:
            result[key] = _unquote(value)
            current_list = None
    return result


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _unique(values) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.append(value)
    return seen
