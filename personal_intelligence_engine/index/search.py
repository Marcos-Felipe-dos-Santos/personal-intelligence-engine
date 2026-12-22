"""Search the document index with FTS5 and return evidence spans.

Every offset in a result is absolute in the document text the chunks were
cut from: for Markdown and text files, the file normalized by
`index.normalize`, so a client can check a quote against the original file;
for PDFs, the extracted text layer (pages joined, page in heading_path), so
the check is against that text, not the PDF bytes. Results are bounded in
count and size so they fit in a model's context.

A search first requires every word of the query. If no chunk has them all (a
whole question, for example), it returns chunks with any content word and says
so in `SearchResult.match`.

Functions take a plain `sqlite3.Connection`, so they work on the read-only
connection from `storage.sqlite.connect_readonly` as well as on the writer.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, field

from personal_intelligence_engine.storage.fts import (
    MATCH_ALL,
    MATCH_ANY,
    build_any_word_query,
    build_fts_query,
    locate_match,
    snippet_window,
)

DEFAULT_TOP_K = 8
MAX_TOP_K = 20
DEFAULT_SNIPPET_CHARS = 400
MAX_SNIPPET_CHARS = 2000
DEFAULT_MAX_TOTAL_CHARS = 12_000
MAX_CONTEXT = 2

# bm25 weights for the chunks_fts columns (text, heading_path): a hit in a
# heading counts twice as much as one in the body.
_BM25_WEIGHTS = (1.0, 2.0)


@dataclass(frozen=True)
class SearchHit:
    document_id: int
    chunk_id: int
    ordinal: int
    source: str
    rel_path: str | None
    url: str | None
    title: str | None
    heading_path: str
    char_start: int
    char_end: int
    match_start: int | None
    match_end: int | None
    snippet_start: int
    snippet_end: int
    snippet: str
    score: float

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SearchResult:
    query: str
    hits: list[SearchHit] = field(default_factory=list)
    truncated: bool = False
    match: str = MATCH_ALL

    def as_dict(self) -> dict:
        return {
            "query": self.query,
            "match": self.match,
            "truncated": self.truncated,
            "hits": [hit.as_dict() for hit in self.hits],
        }


@dataclass(frozen=True)
class ChunkText:
    chunk_id: int
    ordinal: int
    heading_path: str
    char_start: int
    char_end: int
    text: str


@dataclass(frozen=True)
class ChunkContext:
    document_id: int
    chunk_id: int
    ordinal: int
    source: str
    rel_path: str | None
    url: str | None
    title: str | None
    heading_path: str
    char_start: int
    char_end: int
    text: str
    before: list[ChunkText] = field(default_factory=list)
    after: list[ChunkText] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _rows(conn: sqlite3.Connection, sql: str, params: tuple) -> list[dict]:
    cursor = conn.execute(sql, params)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def search_docs(
    conn: sqlite3.Connection,
    query: str,
    *,
    top_k: int = DEFAULT_TOP_K,
    source: str | None = None,
    snippet_chars: int = DEFAULT_SNIPPET_CHARS,
    max_total_chars: int = DEFAULT_MAX_TOTAL_CHARS,
) -> SearchResult:
    """Rank active chunks by BM25 and return at most `top_k` hits with evidence spans.

    `match` in the result is "all" when every word was required and "any" when
    nothing had them all and the hits have only some of the words. Hits stop early (and `truncated` is set) when the snippets would exceed
    `max_total_chars` in total.
    """
    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(f"top_k must be between 1 and {MAX_TOP_K}")
    if not 1 <= snippet_chars <= MAX_SNIPPET_CHARS:
        raise ValueError(f"snippet_chars must be between 1 and {MAX_SNIPPET_CHARS}")
    if max_total_chars < 1:
        raise ValueError("max_total_chars must be positive")
    match_query = build_fts_query(query)
    if match_query is None:
        raise ValueError("query has no searchable words")

    match = MATCH_ALL
    rows = _ranked_chunks(conn, match_query, source, top_k)
    if not rows and (any_word_query := build_any_word_query(query)) is not None:
        rows = _ranked_chunks(conn, any_word_query, source, top_k)
        match = MATCH_ANY if rows else MATCH_ALL

    hits: list[SearchHit] = []
    total = 0
    truncated = False
    for row in rows:
        text = row["text"]
        found = locate_match(text, query, match)
        start, end = snippet_window(text, found, snippet_chars)
        snippet = text[start:end]
        if total + len(snippet) > max_total_chars:
            truncated = True
            break
        total += len(snippet)
        base = row["char_start"]
        hits.append(
            SearchHit(
                document_id=row["document_id"],
                chunk_id=row["chunk_id"],
                ordinal=row["ordinal"],
                source=row["source"],
                rel_path=row["rel_path"],
                url=row["url"],
                title=row["title"],
                heading_path=row["heading_path"],
                char_start=row["char_start"],
                char_end=row["char_end"],
                match_start=base + found[0] if found else None,
                match_end=base + found[1] if found else None,
                snippet_start=base + start,
                snippet_end=base + end,
                snippet=snippet,
                score=-row["rank"],
            )
        )
    return SearchResult(query=query, hits=hits, truncated=truncated, match=match)


def _ranked_chunks(conn: sqlite3.Connection, match_query: str, source: str | None, limit: int) -> list[dict]:
    filters = ["chunks_fts MATCH ?", "d.status = 'active'"]
    params: list[object] = [match_query]
    if source is not None:
        filters.append("s.name = ?")
        params.append(source)
    sql = f"""
        SELECT
            c.id AS chunk_id, c.document_id, c.ordinal, c.text, c.heading_path, c.char_start, c.char_end,
            d.rel_path, d.url, d.title, s.name AS source,
            bm25(chunks_fts, {_BM25_WEIGHTS[0]}, {_BM25_WEIGHTS[1]}) AS rank
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.rowid
        JOIN documents d ON d.id = c.document_id
        JOIN sources s ON s.id = d.source_id
        WHERE {" AND ".join(filters)}
        ORDER BY rank, c.id
        LIMIT ?;
    """
    return _rows(conn, sql, (*params, limit))


def get_chunk(conn: sqlite3.Connection, chunk_id: int, *, context: int = 1) -> ChunkContext | None:
    """A chunk of an active document plus up to `context` neighbours on each side, or None."""
    if not 0 <= context <= MAX_CONTEXT:
        raise ValueError(f"context must be between 0 and {MAX_CONTEXT}")
    found = _rows(
        conn,
        """
        SELECT c.id AS chunk_id, c.document_id, c.ordinal, c.text, c.heading_path, c.char_start, c.char_end,
               d.rel_path, d.url, d.title, s.name AS source
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        JOIN sources s ON s.id = d.source_id
        WHERE c.id = ? AND d.status = 'active';
        """,
        (chunk_id,),
    )
    if not found:
        return None
    row = found[0]
    neighbours = [
        ChunkText(**n)
        for n in _rows(
            conn,
            """
            SELECT id AS chunk_id, ordinal, heading_path, char_start, char_end, text
            FROM chunks
            WHERE document_id = ? AND ordinal BETWEEN ? AND ? AND ordinal != ?
            ORDER BY ordinal;
            """,
            (row["document_id"], row["ordinal"] - context, row["ordinal"] + context, row["ordinal"]),
        )
    ]
    return ChunkContext(
        **row,
        before=[n for n in neighbours if n.ordinal < row["ordinal"]],
        after=[n for n in neighbours if n.ordinal > row["ordinal"]],
    )
