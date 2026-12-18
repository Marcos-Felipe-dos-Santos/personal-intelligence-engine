"""Document index database: migrations, FTS5 sync and layering."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.xfail(strict=True, reason="index package does not exist yet")

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TRIGGERS = {"chunks_fts_ai", "chunks_fts_ad", "chunks_fts_au"}
_TABLES = {"sources", "documents", "chunks", "chunks_fts", "embedding_models", "chunk_vectors", "ingest_runs"}


def _open(tmp_path):
    from personal_intelligence_engine.index.database import open_index_database

    db = open_index_database(tmp_path / "index.db")
    db.run_migrations()
    return db


def _insert_document(db) -> int:
    db.execute("INSERT INTO sources (kind, name, root) VALUES ('folder', 'notas', '/srv/notas');")
    cursor = db.execute(
        "INSERT INTO documents (source_id, rel_path, mime, content_hash, status) VALUES (1, 'a.md', 'text/markdown', ?, 'active');",
        ("0" * 64,),
    )
    return cursor.lastrowid


def test_index_migrations_create_tables_and_triggers(tmp_path):
    db = _open(tmp_path)
    names = {row["name"] for row in db.fetchall("SELECT name FROM sqlite_master;")}
    db.close()

    assert names >= _TABLES
    assert names >= _TRIGGERS


def test_chunks_fts_follows_insert_update_delete_without_accents(tmp_path):
    db = _open(tmp_path)
    doc_id = _insert_document(db)
    chunk_id = db.execute(
        "INSERT INTO chunks (document_id, ordinal, text, heading_path, char_start, char_end, token_estimate, hash) "
        "VALUES (?, 0, 'Decisão sobre AÇÃO de backup', 'Banco', 0, 28, 9, 'h');",
        (doc_id,),
    ).lastrowid

    def hits(term: str) -> list[int]:
        return [row["rowid"] for row in db.fetchall("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?;", (term,))]

    assert hits("acao") == [chunk_id]
    db.execute("UPDATE chunks SET text = 'Outro assunto: restauração' WHERE id = ?;", (chunk_id,))
    assert hits("acao") == []
    assert hits("restauracao") == [chunk_id]
    db.execute("DELETE FROM documents WHERE id = ?;", (doc_id,))
    assert hits("restauracao") == []
    assert db.fetchone("SELECT COUNT(*) AS n FROM chunks;")["n"] == 0
    db.close()


def test_chunk_vectors_are_keyed_by_content_hash(tmp_path):
    db = _open(tmp_path)
    columns = [row["name"] for row in db.fetchall("PRAGMA table_info(chunk_vectors);")]
    pk = [row["name"] for row in db.fetchall("PRAGMA table_info(chunk_vectors);") if row["pk"]]
    db.close()

    assert "chunk_id" not in columns
    assert pk == ["chunk_hash", "model_id"]


def test_index_package_does_not_import_the_journal_app():
    code = (
        "import sys, personal_intelligence_engine.index.database, personal_intelligence_engine.index.chunking; "
        "print(sorted(m for m in sys.modules if m.startswith('personal_intelligence_engine.app')))"
    )
    env = {**os.environ, "PYTHON_DOTENV_DISABLED": "1", "PYTHONPATH": str(_REPO_ROOT)}
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    assert completed.stdout.strip() == "[]"
