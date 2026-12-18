"""FTS5 helpers shared by the journal search and the document index.

Kept in `storage` because both the journal (`app`) and the index use them and
the index must not import `app`.
"""

from __future__ import annotations

import re
import unicodedata

WORD_RE = re.compile(r"\w+")


def build_fts_query(query: str) -> str | None:
    """Turn free text into a safe FTS5 MATCH expression, or None if it has no words.

    Each word is quoted, so FTS5 operators typed by the user (OR, NEAR, -, ^, :)
    are treated as text. Words are ANDed and the last one is a prefix match, so
    an unfinished word still finds results.
    """
    terms = WORD_RE.findall(query)
    if not terms:
        return None
    quoted = [f'"{term}"' for term in terms]
    quoted[-1] += "*"
    return " ".join(quoted)


def query_terms(query: str) -> list[str]:
    """The folded words of a query, in the form the unicode61 tokenizer compares them."""
    return [fold(term) for term in WORD_RE.findall(query)]


def fold(text: str) -> str:
    """Lowercase and strip accents, matching what the unicode61 tokenizer indexes."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def find_first_match(text: str, terms: list[str]) -> tuple[int, int] | None:
    """Offsets in `text` of the earliest word that matches a folded query term.

    The last term is a prefix match, as in `build_fts_query`; the others must
    match a whole word. Offsets refer to the original (unfolded) text.
    """
    if not terms:
        return None
    exact = set(terms[:-1])
    prefix = terms[-1]
    for match in WORD_RE.finditer(text):
        word = fold(match.group())
        if word in exact or word.startswith(prefix):
            return match.start(), match.end()
    return None


def snippet_window(text: str, match: tuple[int, int] | None, width: int) -> tuple[int, int]:
    """A window of at most `width` characters around `match` (or at the start), cut at spaces."""
    if width <= 0:
        raise ValueError("width must be positive")
    if len(text) <= width:
        return 0, len(text)
    if match is None:
        start = 0
    else:
        match_start, match_end = match
        lead = max(0, (width - (match_end - match_start)) // 3)
        start = max(0, min(match_start - lead, len(text) - width))
    end = min(len(text), start + width)
    if start > 0:
        space = text.find(" ", start, match[0] if match else end)
        if space != -1:
            start = space + 1
    if end < len(text):
        space = text.rfind(" ", match[1] if match else start, end)
        if space > start:
            end = space
    return start, end
