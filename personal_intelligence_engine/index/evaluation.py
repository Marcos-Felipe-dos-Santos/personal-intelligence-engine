"""Measure document retrieval: recall@k and MRR per search method and question category.

A questions file lists, for each question, the query a client (such as Claude
via MCP) would send and the documents (rel_path) that should come back. The
same questions run against every method, so the numbers are comparable:

- `like`: the naive baseline, every query word as a case-insensitive substring
  (SQLite LIKE folds ASCII case only, not accents);
- `fts`: `index.search.search_docs` (FTS5, accents and case ignored, BM25);
- `fts-question`: the same search, but with the whole question as the query,
  which is what a client sends when it does not pick keywords.

The hybrid method (FTS5 + embeddings with RRF) is added here when it exists.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from personal_intelligence_engine.index.database import open_index_database
from personal_intelligence_engine.index.ingest import ingest_folder
from personal_intelligence_engine.index.search import MAX_TOP_K, search_docs
from personal_intelligence_engine.storage.fts import WORD_RE

QUESTIONS_VERSION = 1
DEFAULT_K = 5
DEFAULT_MRR_K = 10
METHODS = ("like", "fts", "fts-question")
EVAL_SOURCE = "eval"


@dataclass(frozen=True)
class Question:
    id: str
    category: str
    query: str
    expected: tuple[str, ...]
    question: str = ""
    source: str | None = None


@dataclass(frozen=True)
class Metrics:
    count: int
    recall: float
    mrr: float


@dataclass
class MethodReport:
    overall: Metrics
    by_category: dict[str, Metrics]
    ranks: dict[str, int | None]
    latency_ms_p50: float
    latency_ms_p95: float


@dataclass
class EvaluationReport:
    k: int
    mrr_k: int
    methods: dict[str, MethodReport] = field(default_factory=dict)

    def as_dict(self) -> dict:
        def metrics(m: Metrics) -> dict:
            return {"count": m.count, "recall": m.recall, "mrr": m.mrr}

        return {
            "k": self.k,
            "mrr_k": self.mrr_k,
            "methods": {
                name: {
                    "overall": metrics(report.overall),
                    "by_category": {cat: metrics(m) for cat, m in report.by_category.items()},
                    "latency_ms_p50": report.latency_ms_p50,
                    "latency_ms_p95": report.latency_ms_p95,
                    "ranks": report.ranks,
                }
                for name, report in self.methods.items()
            },
        }


def load_questions(path: Path) -> list[Question]:
    """Read and validate a questions file (JSON, version 1)."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read questions file {path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("version") != QUESTIONS_VERSION:
        raise ValueError(f"questions file must be a JSON object with version {QUESTIONS_VERSION}")
    items = payload.get("questions")
    if not isinstance(items, list) or not items:
        raise ValueError("questions file has no questions")
    questions: list[Question] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"question {index} is not an object")
        missing = [key for key in ("id", "category", "query", "expected") if not item.get(key)]
        if missing:
            raise ValueError(f"question {item.get('id', index)} is missing {', '.join(missing)}")
        expected = item["expected"]
        if not isinstance(expected, list) or not all(isinstance(p, str) and p for p in expected):
            raise ValueError(f"question {item['id']}: expected must be a list of document paths")
        if item["id"] in seen:
            raise ValueError(f"duplicate question id {item['id']}")
        seen.add(item["id"])
        questions.append(
            Question(
                id=str(item["id"]),
                category=str(item["category"]),
                query=str(item["query"]),
                expected=tuple(expected),
                question=str(item.get("question", "")),
                source=item.get("source"),
            )
        )
    return questions


def recall_at(ranks: list[int | None], k: int) -> float:
    """Share of questions whose first expected document is within the top k."""
    if not ranks:
        return 0.0
    return sum(1 for rank in ranks if rank is not None and rank <= k) / len(ranks)


def mrr_at(ranks: list[int | None], k: int) -> float:
    """Mean reciprocal rank, counting only ranks within the top k."""
    if not ranks:
        return 0.0
    return sum(1 / rank for rank in ranks if rank is not None and rank <= k) / len(ranks)


def _distinct(paths: Iterable[str | None]) -> list[str]:
    ordered: list[str] = []
    for path in paths:
        if path is not None and path not in ordered:
            ordered.append(path)
    return ordered


def _like_documents(conn: sqlite3.Connection, query: str, source: str | None) -> list[str]:
    words = WORD_RE.findall(query)
    if not words:
        return []
    clauses = ["d.status = 'active'", *["c.text LIKE ?" for _ in words]]
    params: list[str] = [f"%{word}%" for word in words]
    if source is not None:
        clauses.append("s.name = ?")
        params.append(source)
    rows = conn.execute(
        f"""
        SELECT d.rel_path FROM chunks c
        JOIN documents d ON d.id = c.document_id
        JOIN sources s ON s.id = d.source_id
        WHERE {" AND ".join(clauses)}
        ORDER BY c.id;
        """,
        params,
    ).fetchall()
    return _distinct(row[0] for row in rows)


def _fts_documents(conn: sqlite3.Connection, query: str, source: str | None) -> list[str]:
    try:
        result = search_docs(conn, query, top_k=MAX_TOP_K, source=source, max_total_chars=10**9)
    except ValueError:
        return []
    return _distinct(hit.rel_path for hit in result.hits)


_RANKERS: dict[str, Callable[[sqlite3.Connection, str, str | None], list[str]]] = {
    "like": _like_documents,
    "fts": _fts_documents,
    "fts-question": _fts_documents,
}


def rank_documents(conn: sqlite3.Connection, method: str, query: str, *, source: str | None = None) -> list[str]:
    """Distinct document paths in the order a method returns them."""
    try:
        ranker = _RANKERS[method]
    except KeyError:
        raise ValueError(f"unknown method {method!r}; known: {', '.join(_RANKERS)}") from None
    return ranker(conn, query, source)


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def evaluate(
    conn: sqlite3.Connection,
    questions: list[Question],
    *,
    methods: Iterable[str] = METHODS,
    k: int = DEFAULT_K,
    mrr_k: int = DEFAULT_MRR_K,
) -> EvaluationReport:
    """Run every question through every method and compute recall@k, MRR@mrr_k and latency."""
    report = EvaluationReport(k=k, mrr_k=mrr_k)
    for method in methods:
        ranks: dict[str, int | None] = {}
        latencies: list[float] = []
        for question in questions:
            text = question.question or question.query if method == "fts-question" else question.query
            started = time.perf_counter()
            documents = rank_documents(conn, method, text, source=question.source)
            latencies.append((time.perf_counter() - started) * 1000)
            positions = [documents.index(path) + 1 for path in question.expected if path in documents]
            ranks[question.id] = min(positions) if positions else None

        def metrics(ids: list[str], ranks: dict[str, int | None] = ranks) -> Metrics:
            values = [ranks[i] for i in ids]
            return Metrics(count=len(values), recall=recall_at(values, k), mrr=mrr_at(values, mrr_k))

        categories = sorted({q.category for q in questions})
        report.methods[method] = MethodReport(
            overall=metrics([q.id for q in questions]),
            by_category={cat: metrics([q.id for q in questions if q.category == cat]) for cat in categories},
            ranks=ranks,
            latency_ms_p50=round(statistics.median(latencies), 3) if latencies else 0.0,
            latency_ms_p95=round(_percentile(latencies, 0.95), 3),
        )
    return report


def evaluate_corpus(
    corpus: Path,
    questions: list[Question],
    *,
    work_dir: Path | None = None,
    methods: Iterable[str] = METHODS,
    k: int = DEFAULT_K,
    mrr_k: int = DEFAULT_MRR_K,
) -> EvaluationReport:
    """Index `corpus` into a throwaway index.db (deleted afterwards) and evaluate it."""
    with tempfile.TemporaryDirectory(prefix="pie-eval-", dir=work_dir) as tmp:
        db = open_index_database(Path(tmp) / "eval-index.db")
        try:
            db.run_migrations()
            ingest_folder(db, corpus, source_name=EVAL_SOURCE, stability_seconds=0)
            scoped = [
                Question(q.id, q.category, q.query, q.expected, q.question, source=None) for q in questions
            ]
            return evaluate(db.connection, scoped, methods=methods, k=k, mrr_k=mrr_k)
        finally:
            db.close()
