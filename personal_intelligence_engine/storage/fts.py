"""FTS5 helpers shared by the journal search and the document index.

Kept in `storage` because both the journal (`app`) and the index use them and
the index must not import `app`.
"""

from __future__ import annotations

import re
import unicodedata

WORD_RE = re.compile(r"\w+")

# How a result matched: every word of the query, or (fallback) at least one of them.
MATCH_ALL = "all"
MATCH_ANY = "any"

# Words that say nothing about the subject of a question, folded (no accents).
# Only the any-word search drops them; the all-words search keeps every word.
STOPWORDS = frozenset(
    """
    a ao aos as da das de do dos e em na nas no nos o os ou para pela pelas pelo pelos por pra pro
    com sem sobre entre ate desde um uma uns umas
    que qual quais quem quando onde como quanto quanta quantos quantas porque
    eu voce ele ela eles elas me mim meu meus minha minhas seu seus sua suas se lhe
    esse essa esses essas isso este esta estes estas isto aquele aquela aquilo aqui ali la
    eh ser sou era eram foi foram sao estar estou estava estao ter tem tenho tinha tive ha
    ja nao sim mais muito so tambem
    an and are did do does for from how in is it my of on or the to was were what when where which who why with
    """.split()  # noqa: SIM905 -- a word list reads better in lines than as 130 quoted items
)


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


def content_words(query: str) -> list[str]:
    """Distinct words of a query without stopwords, as typed and in order of appearance."""
    words: dict[str, str] = {}
    for word in WORD_RE.findall(query):
        words.setdefault(fold(word), word)
    return [word for folded, word in words.items() if folded not in STOPWORDS]


def build_any_word_query(query: str) -> str | None:
    """MATCH expression for texts with at least one content word, or None if only stopwords are left.

    The fallback for whole questions, whose words rarely all appear in one
    text. There is no prefix match here: with alternatives, a short last word
    would match far too much.
    """
    words = content_words(query)
    return " OR ".join(f'"{word}"' for word in words) if words else None


def query_terms(query: str) -> list[str]:
    """The folded words of a query, in the form the unicode61 tokenizer compares them."""
    return [fold(term) for term in WORD_RE.findall(query)]


def fold(text: str) -> str:
    """Lowercase and strip accents, matching what the unicode61 tokenizer indexes."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def find_first_match(text: str, terms: list[str], *, prefix: bool = True) -> tuple[int, int] | None:
    """Offsets in `text` of the earliest word that matches a folded query term.

    With `prefix`, the last term is a prefix match, as in `build_fts_query`; the
    others must match a whole word. Offsets refer to the original (unfolded) text.
    """
    if not terms:
        return None
    exact = set(terms[:-1] if prefix else terms)
    for match in WORD_RE.finditer(text):
        word = fold(match.group())
        if word in exact or (prefix and word.startswith(terms[-1])):
            return match.start(), match.end()
    return None


def locate_match(text: str, query: str, match: str = MATCH_ALL) -> tuple[int, int] | None:
    """Offsets of the first word of `text` that made it a result of `query` (see MATCH_ALL and MATCH_ANY)."""
    if match == MATCH_ANY:
        return find_first_match(text, [fold(word) for word in content_words(query)], prefix=False)
    return find_first_match(text, query_terms(query))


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
