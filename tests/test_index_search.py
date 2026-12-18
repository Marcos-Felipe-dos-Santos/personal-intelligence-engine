"""Document search: FTS5 over chunks, with evidence spans that point back into the source text."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

pytestmark = pytest.mark.xfail(reason="index search not implemented yet (PR 13)", strict=True)

_REPO_ROOT = Path(__file__).resolve().parents[1]

NOTE = (
    "---\ntitle: Plano do servidor\n---\n"
    "# Servidor\n\nIntrodução curta.\n\n"
    "## Decisões\n\nA AÇÃO principal é migrar o backup para o homelab.\n"
)


@pytest.fixture
def db(tmp_path):
    from personal_intelligence_engine.index.database import open_index_database

    database = open_index_database(tmp_path / "index.db")
    database.run_migrations()
    yield database
    database.close()


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "Projetos").mkdir(parents=True)
    (root / "Projetos" / "servidor.md").write_text(NOTE, encoding="utf-8", newline="\n")
    (root / "diario.txt").write_text("Dia calmo, sem nada de backup.\n", encoding="utf-8", newline="\n")
    return root


def _ingest(db, root, source="notas"):
    from personal_intelligence_engine.index.ingest import ingest_folder

    return ingest_folder(db, root, source_name=source, stability_seconds=0)


def test_fts_query_sanitizes_operators():
    from personal_intelligence_engine.storage.fts import build_fts_query

    assert build_fts_query('acao OR -backup NEAR( "x') == '"acao" "OR" "backup" "NEAR" "x"*'
    assert build_fts_query("  -- ()  ") is None


def test_search_docs_returns_evidence_span(db, vault):
    from personal_intelligence_engine.index.search import search_docs
    from personal_intelligence_engine.storage.fts import fold

    from personal_intelligence_engine.index.normalize import normalize_text

    _ingest(db, vault)

    result = search_docs(db.connection, "acao")

    assert len(result.hits) == 1
    hit = result.hits[0]
    assert hit.source == "notas"
    assert hit.rel_path == "Projetos/servidor.md"
    assert hit.title == "Plano do servidor"
    assert "Decisões" in hit.heading_path
    assert hit.score > 0
    text = normalize_text((vault / "Projetos" / "servidor.md").read_text(encoding="utf-8"))
    # Every offset is absolute in the normalized document text, so a client can verify the quote.
    assert hit.char_start <= hit.match_start < hit.match_end <= hit.char_end
    assert fold(text[hit.match_start : hit.match_end]) == "acao"
    assert hit.snippet == text[hit.snippet_start : hit.snippet_end]
    assert hit.char_start <= hit.snippet_start <= hit.match_start
    assert "AÇÃO" in hit.snippet


def test_search_docs_ranks_heading_matches_and_ignores_inactive(db, vault):
    from personal_intelligence_engine.index.search import search_docs

    (vault / "backup.md").write_text("# Backup\n\nRotina simples.\n", encoding="utf-8", newline="\n")
    _ingest(db, vault)

    paths = [hit.rel_path for hit in search_docs(db.connection, "backup").hits]
    assert paths[0] == "backup.md"
    assert set(paths) == {"backup.md", "Projetos/servidor.md", "diario.txt"}

    (vault / "backup.md").unlink()
    _ingest(db, vault)
    assert "backup.md" not in [hit.rel_path for hit in search_docs(db.connection, "backup").hits]


def test_search_docs_filters_by_source(db, vault, tmp_path):
    from personal_intelligence_engine.index.search import search_docs

    other = tmp_path / "docs"
    other.mkdir()
    (other / "manual.txt").write_text("Manual do backup externo.\n", encoding="utf-8")
    _ingest(db, vault)
    _ingest(db, other, source="documentos")

    hits = search_docs(db.connection, "backup", source="documentos").hits
    assert [(hit.source, hit.rel_path) for hit in hits] == [("documentos", "manual.txt")]
    assert search_docs(db.connection, "backup", source="inexistente").hits == []


def test_search_docs_rejects_query_without_terms(db):
    from personal_intelligence_engine.index.search import search_docs

    with pytest.raises(ValueError, match="no searchable words"):
        search_docs(db.connection, " -- () ")


def test_search_docs_respects_size_limits(db, tmp_path):
    from personal_intelligence_engine.index.search import MAX_TOP_K, search_docs

    root = tmp_path / "muitos"
    root.mkdir()
    for i in range(30):
        body = f"Nota {i}. " + "Texto longo sobre o servidor do homelab e o backup. " * 30
        (root / f"nota{i:02}.md").write_text(body, encoding="utf-8")
    _ingest(db, root)

    assert MAX_TOP_K == 20
    with pytest.raises(ValueError, match="top_k"):
        search_docs(db.connection, "backup", top_k=MAX_TOP_K + 1)

    full = search_docs(db.connection, "backup", top_k=20, snippet_chars=200)
    assert len(full.hits) == 20
    assert all(len(hit.snippet) <= 200 for hit in full.hits)
    assert full.truncated is False

    capped = search_docs(db.connection, "backup", top_k=20, snippet_chars=200, max_total_chars=900)
    assert sum(len(hit.snippet) for hit in capped.hits) <= 900
    assert 0 < len(capped.hits) < 20
    assert capped.truncated is True


def test_get_chunk_context_uses_neighbors(db, tmp_path):
    from personal_intelligence_engine.index.search import get_chunk

    root = tmp_path / "longo"
    root.mkdir()
    body = "\n\n".join(f"Parágrafo {i}. " + "conteúdo de exemplo para o chunker. " * 40 for i in range(8))
    (root / "longo.md").write_text(body, encoding="utf-8")
    _ingest(db, root)
    chunks = db.fetchall("SELECT id, ordinal, text FROM chunks ORDER BY ordinal;")
    assert len(chunks) >= 3
    middle = chunks[1]

    result = get_chunk(db.connection, middle["id"], context=1)

    assert result is not None
    assert result.chunk_id == middle["id"]
    assert result.text == middle["text"]
    assert result.rel_path == "longo.md"
    assert [c.ordinal for c in result.before] == [0]
    assert [c.ordinal for c in result.after] == [2]
    assert result.after[0].text == chunks[2]["text"]
    assert get_chunk(db.connection, 999_999) is None
    with pytest.raises(ValueError, match="context"):
        get_chunk(db.connection, middle["id"], context=3)

    (root / "longo.md").unlink()
    _ingest(db, root)
    assert get_chunk(db.connection, middle["id"]) is None


def test_search_works_on_a_readonly_connection(db, vault, tmp_path):
    from personal_intelligence_engine.index.search import search_docs

    from personal_intelligence_engine.storage.sqlite import connect_readonly

    _ingest(db, vault)
    conn = connect_readonly(tmp_path / "index.db")
    try:
        assert [hit.rel_path for hit in search_docs(conn, "homelab").hits] == ["Projetos/servidor.md"]
    finally:
        conn.close()


def test_search_module_does_not_import_the_journal_app():
    code = (
        "import sys, personal_intelligence_engine.index.search; "
        "print(sorted(m for m in sys.modules if m.startswith('personal_intelligence_engine.app')))"
    )
    env = {**os.environ, "PYTHON_DOTENV_DISABLED": "1", "PYTHONPATH": str(_REPO_ROOT)}
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    assert completed.stdout.strip() == "[]"


def test_cli_index_search(monkeypatch, tmp_path, vault):
    from personal_intelligence_engine.app.cli.commands import cli

    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    runner = CliRunner()

    missing = runner.invoke(cli, ["index", "search", "acao"])
    assert missing.exit_code == 0, missing.output
    assert "No index yet" in missing.output
    assert not (tmp_path / "home" / "index.db").exists()

    runner.invoke(cli, ["index", "ingest", str(vault), "--source", "notas", "--stability-seconds", "0"])
    result = runner.invoke(cli, ["index", "search", "acao"])

    assert result.exit_code == 0, result.output
    assert "notas:Projetos/servidor.md" in result.output
    assert re.search(r"chars \d+-\d+", result.output)
    assert "AÇÃO" in result.output

    empty = runner.invoke(cli, ["index", "search", "--", "--"])
    assert empty.exit_code != 0
    assert "no searchable words" in empty.output


def test_journal_search_snippet_shows_the_match(monkeypatch, tmp_path):
    from personal_intelligence_engine.app.cli.commands import cli

    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    runner = CliRunner()
    content = "Começo do dia com café e leitura. " * 10 + "No fim decidi trocar o roteador."
    assert runner.invoke(cli, ["add", content]).exit_code == 0

    result = runner.invoke(cli, ["search", "roteador"])

    assert result.exit_code == 0, result.output
    snippet_line = next(line for line in result.output.splitlines() if line.startswith("Snippet:"))
    assert "roteador" in snippet_line
