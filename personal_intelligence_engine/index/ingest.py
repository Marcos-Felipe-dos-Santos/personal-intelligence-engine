"""Incremental folder ingestion into index.db.

One run:

1. scan the folder (sources.folder.scan_folder);
2. known paths: unchanged (mtime_ns, size) are skipped; otherwise the file is
   hashed, and only a new hash re-parses and re-chunks it;
3. new paths are reconciled only after the full scan, so moves are detected
   no matter the walk order: a new path whose hash matches a document that
   disappeared is a **move** (same document id, same chunks); a new path with
   a tombstone (status 'deleted') reactivates it; anything else is added;
4. documents whose path disappeared are marked 'deleted' and lose their chunks;
5. duplicates (same content hash, same source) keep no chunks and point to
   the canonical document; when the canonical one is deleted or changes, the
   oldest duplicate is promoted and indexed.

Chunks are upserted by (document_id, ordinal), so ids of unchanged ordinals
stay stable for evidence spans already handed out. Vectors whose chunk hash
no longer exists are removed at the end. Every run is recorded in ingest_runs.

Files are read, parsed and chunked outside any transaction, so a large PDF does
not keep other writers waiting, and one at a time, so memory use depends on the
largest file and not on how many are new.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from personal_intelligence_engine.index.chunking import Chunk, chunk_document
from personal_intelligence_engine.index.normalize import NORM_VERSION
from personal_intelligence_engine.index.parsers import ParsedDocument
from personal_intelligence_engine.index.parsers import pdf as pdf_parser
from personal_intelligence_engine.index.parsers.markdown import parse_markdown
from personal_intelligence_engine.index.parsers.text import decode_bytes, parse_text
from personal_intelligence_engine.index.sources.folder import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_PDF_BYTES,
    DEFAULT_STABILITY_SECONDS,
    ScannedFile,
    scan_folder,
)
from personal_intelligence_engine.storage.diary_marker import is_diary_file
from personal_intelligence_engine.storage.sqlite import SQLiteDatabase

# Statuses of documents whose file is expected to exist. "skipped" documents
# (PDF without text, encrypted, parser missing) are kept, not re-parsed while
# unchanged, and marked deleted when their file goes away.
_LIVE_STATUSES = ("active", "duplicate", "error", "skipped")
_MISSING_PARSER = "missing_parser"


@dataclass
class IngestStats:
    run_id: int = 0
    scanned: int = 0
    added: int = 0
    updated: int = 0
    moved: int = 0
    deleted: int = 0
    skipped: int = 0
    deferred: int = 0
    errors: int = 0


def ingest_folder(
    db: SQLiteDatabase,
    root: Path,
    *,
    source_name: str,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_pdf_bytes: int = DEFAULT_MAX_PDF_BYTES,
    stability_seconds: float = DEFAULT_STABILITY_SECONDS,
    now: float | None = None,
) -> IngestStats:
    root = Path(root).resolve()
    stats = IngestStats()
    with db.transaction():
        source_id = _ensure_source(db, source_name, root)
        stats.run_id = db.execute(
            "INSERT INTO ingest_runs (source_id, started_at, status) VALUES (?, ?, 'running');",
            (source_id, _now()),
        ).lastrowid
    try:
        _run(
            db,
            root,
            source_id,
            stats,
            max_bytes=max_bytes,
            max_pdf_bytes=max_pdf_bytes,
            stability_seconds=stability_seconds,
            now=now,
        )
    except Exception as exc:
        _finish(db, stats, "error", error=f"{type(exc).__name__}: {exc}")
        raise
    _finish(db, stats, "ok")
    return stats


def _run(db, root, source_id, stats, *, max_bytes, max_pdf_bytes, stability_seconds, now) -> None:
    scan = scan_folder(
        root, max_bytes=max_bytes, max_pdf_bytes=max_pdf_bytes, stability_seconds=stability_seconds, now=now
    )
    stats.scanned, stats.skipped, stats.deferred = len(scan.files), scan.skipped, scan.deferred
    rows = {row["rel_path"]: dict(row) for row in db.fetchall("SELECT * FROM documents WHERE source_id = ?;", (source_id,))}

    new_files: list[tuple[ScannedFile, str]] = []
    for rel_path, scanned in scan.files.items():
        row = rows.get(rel_path)
        if row is not None and row["status"] in _LIVE_STATUSES:
            retry = _parser_now_available(row)
            if row["mtime_ns"] == scanned.mtime_ns and row["size"] == scanned.size and not retry:
                continue
            data = scanned.path.read_bytes()
            digest = _sha256(data)
            if digest == row["content_hash"] and row["norm_version"] == NORM_VERSION and not retry:
                with db.transaction():
                    _touch(db, row["id"], scanned)
                continue
            prepared = _prepare(data, scanned)
            with db.transaction():
                status = _store(db, source_id, row["id"], scanned, digest, prepared)
            stats.updated += 1
            stats.errors += status == "error"
        else:
            # Only the hash is kept: the content of every new file at once may not fit in memory.
            new_files.append((scanned, _sha256(scanned.path.read_bytes())))

    missing = [row for rel, row in rows.items() if row["status"] in _LIVE_STATUSES and rel not in scan.present]
    missing_by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in missing:
        missing_by_hash[row["content_hash"]].append(row)

    for scanned, digest in new_files:
        tombstone = rows.get(scanned.rel_path)
        if missing_by_hash.get(digest):
            moved = missing_by_hash[digest].pop(0)
            missing.remove(moved)
            with db.transaction():
                if tombstone is not None:
                    db.execute("DELETE FROM documents WHERE id = ?;", (tombstone["id"],))
                db.execute(
                    "UPDATE documents SET rel_path = ?, mtime_ns = ?, size = ?, updated_at = ? WHERE id = ?;",
                    (scanned.rel_path, scanned.mtime_ns, scanned.size, _now(), moved["id"]),
                )
            stats.moved += 1
            continue
        try:
            data = scanned.path.read_bytes()
        except FileNotFoundError:  # removed since the scan; it was never indexed
            stats.deferred += 1
            continue
        digest = _sha256(data)  # the file may have changed since the scan
        prepared = _prepare(data, scanned)
        with db.transaction():
            if tombstone is not None:
                doc_id = tombstone["id"]
            else:
                doc_id = db.execute(
                    "INSERT INTO documents (source_id, rel_path, mime, content_hash, status) VALUES (?, ?, ?, ?, 'active');",
                    (source_id, scanned.rel_path, scanned.mime, digest),
                ).lastrowid
            status = _store(db, source_id, doc_id, scanned, digest, prepared)
        stats.added += 1
        stats.errors += status == "error"

    for row in missing:
        with db.transaction():
            db.execute("DELETE FROM chunks WHERE document_id = ?;", (row["id"],))
            db.execute(
                "UPDATE documents SET status = 'deleted', deleted_at = ?, duplicate_of = NULL, updated_at = ? WHERE id = ?;",
                (_now(), _now(), row["id"]),
            )
        stats.deleted += 1

    _resolve_duplicates(db, root, source_id, scan.files)
    with db.transaction():
        db.execute("DELETE FROM chunk_vectors WHERE chunk_hash NOT IN (SELECT hash FROM chunks);")


def _parser_now_available(row: dict[str, Any]) -> bool:
    """A document skipped for lack of a parser is retried once the parser is installed."""
    if row["status"] != "skipped" or not (row["error"] or "").startswith(_MISSING_PARSER):
        return False
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


@dataclass(frozen=True)
class _Prepared:
    """A parsed and chunked file, ready to be written; or why it cannot be indexed."""

    title: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    chunks: list[Chunk] = field(default_factory=list)
    failure: tuple[str, str] | None = None  # (document status, reason)


def _prepare(data: bytes, scanned: ScannedFile) -> _Prepared:
    """Parse and chunk a file. Slow for large PDFs, so call it outside any transaction."""
    try:
        parsed, meta = _parse_bytes(data, scanned)
    except pdf_parser.UnindexableDocumentError as exc:
        return _Prepared(failure=("skipped", str(exc)))
    except pdf_parser.DocumentParseError as exc:
        return _Prepared(failure=("error", str(exc)))
    return _Prepared(title=parsed.title, meta=meta, chunks=chunk_document(parsed))


def _store(db, source_id: int, doc_id: int, scanned: ScannedFile, digest: str, prepared: _Prepared) -> str:
    """Write a prepared file to its document row, or mark it as a duplicate; return its status.

    A file that cannot be indexed is recorded on its document row ('skipped' with
    the reason, or 'error' for a corrupt file) without stopping the run.
    """
    if prepared.failure is not None:
        return _record_unindexed(db, doc_id, scanned, digest, *prepared.failure)
    canonical = db.fetchone(
        "SELECT id FROM documents WHERE source_id = ? AND content_hash = ? AND status = 'active' AND id != ? "
        "ORDER BY id LIMIT 1;",
        (source_id, digest, doc_id),
    )
    status = "duplicate" if canonical is not None else "active"
    db.execute(
        """
        UPDATE documents
        SET rel_path = ?, title = ?, mime = ?, content_hash = ?, norm_version = ?, mtime_ns = ?, size = ?,
            meta_json = ?, status = ?, duplicate_of = ?, error = NULL, deleted_at = NULL, updated_at = ?
        WHERE id = ?;
        """,
        (
            scanned.rel_path,
            prepared.title,
            scanned.mime,
            digest,
            NORM_VERSION,
            scanned.mtime_ns,
            scanned.size,
            json.dumps(prepared.meta, ensure_ascii=False),
            status,
            canonical["id"] if canonical is not None else None,
            _now(),
            doc_id,
        ),
    )
    if status == "duplicate":
        db.execute("DELETE FROM chunks WHERE document_id = ?;", (doc_id,))
    else:
        _upsert_chunks(db, doc_id, prepared.chunks)
    return status


def _record_unindexed(db, doc_id: int, scanned: ScannedFile, digest: str, status: str, reason: str) -> str:
    db.execute(
        """
        UPDATE documents
        SET rel_path = ?, title = ?, mime = ?, content_hash = ?, norm_version = ?, mtime_ns = ?, size = ?,
            meta_json = '{}', status = ?, duplicate_of = NULL, error = ?, deleted_at = NULL, updated_at = ?
        WHERE id = ?;
        """,
        (
            scanned.rel_path,
            scanned.path.stem,
            scanned.mime,
            digest,
            NORM_VERSION,
            scanned.mtime_ns,
            scanned.size,
            status,
            reason[:500],
            _now(),
            doc_id,
        ),
    )
    db.execute("DELETE FROM chunks WHERE document_id = ?;", (doc_id,))
    return status


def _upsert_chunks(db, doc_id: int, chunks: list[Chunk]) -> None:
    existing = {
        row["ordinal"]: row for row in db.fetchall("SELECT * FROM chunks WHERE document_id = ?;", (doc_id,))
    }
    for chunk in chunks:
        values = (chunk.text, chunk.heading_path, chunk.char_start, chunk.char_end, chunk.token_estimate, chunk.hash)
        row = existing.get(chunk.ordinal)
        if row is None:
            db.execute(
                "INSERT INTO chunks (document_id, ordinal, text, heading_path, char_start, char_end, token_estimate, hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
                (doc_id, chunk.ordinal, *values),
            )
        elif tuple(row[k] for k in ("text", "heading_path", "char_start", "char_end", "token_estimate", "hash")) != values:
            db.execute(
                "UPDATE chunks SET text = ?, heading_path = ?, char_start = ?, char_end = ?, token_estimate = ?, hash = ? "
                "WHERE id = ?;",
                (*values, row["id"]),
            )
    db.execute("DELETE FROM chunks WHERE document_id = ? AND ordinal >= ?;", (doc_id, len(chunks)))


def remove_source(db: SQLiteDatabase, source_id: int) -> int:
    """Forget a source and everything indexed from it; return how many documents. The files are not touched."""
    with db.transaction():
        db.execute("UPDATE documents SET duplicate_of = NULL WHERE source_id = ?;", (source_id,))
        db.execute("DELETE FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE source_id = ?);", (source_id,))
        removed = db.execute("DELETE FROM documents WHERE source_id = ?;", (source_id,)).rowcount
        db.execute("DELETE FROM ingest_runs WHERE source_id = ?;", (source_id,))
        db.execute("DELETE FROM sources WHERE id = ?;", (source_id,))
    return removed


def _resolve_duplicates(db, root: Path, source_id: int, files: dict[str, ScannedFile]) -> None:
    """Re-point duplicates at a live canonical document, or promote the oldest one."""
    duplicates = db.fetchall(
        "SELECT * FROM documents WHERE source_id = ? AND status = 'duplicate' ORDER BY id;", (source_id,)
    )
    for dup in duplicates:
        canonical = db.fetchone(
            "SELECT id FROM documents WHERE source_id = ? AND content_hash = ? AND status = 'active' "
            "ORDER BY id LIMIT 1;",
            (source_id, dup["content_hash"]),
        )
        if canonical is not None:
            if canonical["id"] != dup["duplicate_of"]:
                with db.transaction():
                    db.execute("UPDATE documents SET duplicate_of = ? WHERE id = ?;", (canonical["id"], dup["id"]))
            continue
        scanned = files.get(dup["rel_path"])
        if scanned is None:  # not readable in this run (deferred); retry next run
            continue
        data = (root / dup["rel_path"]).read_bytes()
        prepared = _prepare(data, scanned)
        with db.transaction():
            _store(db, source_id, dup["id"], scanned, _sha256(data), prepared)


def _parse_bytes(data: bytes, scanned: ScannedFile) -> tuple[ParsedDocument, dict[str, Any]]:
    if scanned.mime == "application/pdf":
        parsed = pdf_parser.parse_pdf(data, filename=scanned.path.name)
        return parsed, dict(parsed.meta)
    text, encoding = decode_bytes(data)
    if is_diary_file(text.replace("\r\n", "\n")):
        raise pdf_parser.UnindexableDocumentError("diary", "generated by PIE from the diary, which stays out of the index")
    parsed = _parse(text, scanned)
    return parsed, {**parsed.meta, "encoding": encoding}


def _parse(text: str, scanned: ScannedFile) -> ParsedDocument:
    if scanned.mime == "text/markdown":
        return parse_markdown(text, filename=scanned.path.name)
    return parse_text(text, filename=scanned.path.name)


def _ensure_source(db, name: str, root: Path) -> int:
    row = db.fetchone("SELECT id, kind, root FROM sources WHERE name = ?;", (name,))
    if row is None:
        return db.execute("INSERT INTO sources (kind, name, root) VALUES ('folder', ?, ?);", (name, str(root))).lastrowid
    if row["kind"] != "folder":
        raise ValueError(f"Source '{name}' is a {row['kind']} source, not a folder.")
    if row["root"] != str(root):
        # The same synced folder can live at a different path on another machine.
        db.execute("UPDATE sources SET root = ? WHERE id = ?;", (str(root), row["id"]))
    return row["id"]


def _touch(db, doc_id: int, scanned: ScannedFile) -> None:
    db.execute(
        "UPDATE documents SET mtime_ns = ?, size = ? WHERE id = ?;", (scanned.mtime_ns, scanned.size, doc_id)
    )


def _finish(db, stats: IngestStats, status: str, *, error: str | None = None) -> None:
    with db.transaction():
        db.execute(
            """
            UPDATE ingest_runs
            SET finished_at = ?, status = ?, scanned = ?, added = ?, updated = ?, moved = ?, deleted = ?,
                skipped = ?, errors = ?, error = ?
            WHERE id = ?;
            """,
            (
                _now(),
                status,
                stats.scanned,
                stats.added,
                stats.updated,
                stats.moved,
                stats.deleted,
                stats.skipped,
                stats.errors,
                error,
                stats.run_id,
            ),
        )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat()
