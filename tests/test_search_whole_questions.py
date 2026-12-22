"""Whole questions find documents and entries: any-word fallback after the all-words search."""

from pathlib import Path

import pytest
from click.testing import CliRunner

FIXTURES = Path(__file__).parent / "fixtures" / "rag_eval"
CORPUS = FIXTURES / "corpus"
QUESTIONS = FIXTURES / "questions.json"

pytestmark = pytest.mark.xfail(strict=True, reason="search requires every word of the question")


@pytest.fixture
def db(tmp_path):
    from personal_intelligence_engine.index.database import open_index_database
    from personal_intelligence_engine.index.ingest import ingest_folder

    root = tmp_path / "docs"
    root.mkdir()
    (root / "backup.md").write_text("# Backup\n\nA retenção é de 14 cópias diárias.\n", encoding="utf-8")
    (root / "rede.md").write_text("# Rede\n\nO roteador fica na sala.\n", encoding="utf-8")
    database = open_index_database(tmp_path / "index.db")
    database.run_migrations()
    ingest_folder(database, root, source_name="notas", stability_seconds=0)
    yield database
    database.close()


@pytest.fixture
def app(monkeypatch, tmp_path):
    from personal_intelligence_engine.app.main import PIEApp

    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    application = PIEApp()
    yield application
    application.close()


def test_any_word_query_drops_stopwords_and_prefix():
    from personal_intelligence_engine.storage.fts import build_any_word_query

    assert build_any_word_query("Qual é a retenção do backup?") == '"retenção" OR "backup"'
    assert build_any_word_query("backup OR backup") == '"backup"'
    # Nothing but stopwords: an any-word search would match almost every text.
    assert build_any_word_query("o que é isso?") is None


def test_whole_question_finds_the_document(db):
    from personal_intelligence_engine.index.search import search_docs

    result = search_docs(db.connection, "Qual é a política de retenção do backup?")

    assert [hit.rel_path for hit in result.hits] == ["backup.md"]
    assert result.match == "any"
    assert "retenção" in result.hits[0].snippet
    assert result.as_dict()["match"] == "any"


def test_all_words_match_wins_over_any_word(db):
    from personal_intelligence_engine.index.search import search_docs

    result = search_docs(db.connection, "retencao copias")

    assert result.match == "all"
    assert [hit.rel_path for hit in result.hits] == ["backup.md"]


def test_question_made_of_stopwords_finds_nothing(db):
    from personal_intelligence_engine.index.search import search_docs

    result = search_docs(db.connection, "o que é isso aqui?")

    assert result.hits == []
    assert result.match == "all"


def test_journal_whole_question_is_the_last_resort(app):
    backup = app.add_entry("Decidi guardar 14 cópias do backup do servidor")
    app.add_entry("Ajustar o pipeline de ingestao")

    found = app.search_entries("Quantas cópias do backup eu decidi manter?")
    assert [row["structured_entry_id"] for row in found] == [backup["structured_entry_id"]]
    assert found[0]["match"] == "any"

    # An unfinished word still uses the substring search, before the any-word one.
    partial = app.search_entries("ipelin")
    assert len(partial) == 1
    assert partial[0]["match"] == "all"


def test_evaluation_measures_whole_questions(tmp_path):
    from personal_intelligence_engine.index.evaluation import evaluate_corpus, load_questions

    report = evaluate_corpus(CORPUS, load_questions(QUESTIONS), work_dir=tmp_path)

    whole = report.methods["fts-question"]
    assert whole.by_category["lexical"].recall >= 0.8
    assert whole.by_category["accent"].recall >= 0.8
    # Short queries must not get worse.
    short = report.methods["fts"]
    assert short.by_category["lexical"].recall == 1.0
    assert short.by_category["accent"].recall == 1.0


def test_clients_are_told_the_match_is_approximate(monkeypatch, tmp_path):
    from personal_intelligence_engine.app.cli.commands import cli

    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    runner = CliRunner()
    assert runner.invoke(cli, ["add", "Decidi guardar 14 cópias do backup"]).exit_code == 0
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "backup.md").write_text("# Backup\n\nRetenção de 14 cópias.\n", encoding="utf-8")
    ingest = ["index", "ingest", str(docs), "--source", "notas", "--stability-seconds", "0"]
    assert runner.invoke(cli, ingest).exit_code == 0

    for command in (["search"], ["index", "search"]):
        result = runner.invoke(cli, [*command, "Quantas cópias do backup existem hoje?"])
        assert result.exit_code == 0, result.output
        assert "No result has every word" in result.output

    from personal_intelligence_engine.app.config import Config
    from personal_intelligence_engine.mcp_server.tools import PIETools

    tools = PIETools.open(Config())
    try:
        assert tools.search_memory("Quantas cópias do backup existem hoje?")["match"] == "any"
        assert tools.search_docs("Quantas cópias do backup existem hoje?")["match"] == "any"
    finally:
        tools.close()
