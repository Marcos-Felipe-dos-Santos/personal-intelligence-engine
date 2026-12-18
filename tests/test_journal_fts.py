"""Journal search uses FTS5: accent- and case-insensitive, ranked, with a substring fallback."""

import shutil
import sqlite3

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp
from personal_intelligence_engine.app.repositories.database import Database

_FTS_TRIGGERS = {"structured_entries_fts_ai", "structured_entries_fts_au", "structured_entries_fts_ad"}


def _config(tmp_path, **overrides) -> Config:
    return Config(
        database_path=tmp_path / "pie.db",
        notes_dir=tmp_path / "notes",
        reports_dir=tmp_path / "reports",
        extractor_backend="fake",
        **overrides,
    )


@pytest.fixture
def app(tmp_path):
    application = PIEApp(_config(tmp_path))
    yield application
    application.close()


def _ids(results: list[dict]) -> set[str]:
    return {row["structured_entry_id"] for row in results}


@pytest.mark.xfail(strict=True, reason="LIKE search does not ignore accents")
def test_search_matches_without_accents(app):
    created = app.add_entry("Decisão: ação imediata no backup do servidor")

    assert created["structured_entry_id"] in _ids(app.search_entries("acao"))


@pytest.mark.xfail(strict=True, reason="SQLite LIKE is case-insensitive only for ASCII")
def test_search_is_case_insensitive_for_non_ascii(app):
    created = app.add_entry("AÇÃO URGENTE no servidor de arquivos")

    assert created["structured_entry_id"] in _ids(app.search_entries("ação"))


@pytest.mark.xfail(strict=True, reason="no FTS index yet")
def test_search_ranks_summary_and_tags_above_raw_content(app):
    # Created first, so a date-ordered search would list it last.
    in_project = app.add_entry("Configurar backup noturno", project="homelab")
    in_content = app.add_entry("Longa nota sobre o dia, filmes e cafe; no fim citei homelab de passagem")

    results = app.search_entries("homelab")

    assert [row["structured_entry_id"] for row in results][:2] == [
        in_project["structured_entry_id"],
        in_content["structured_entry_id"],
    ]
    assert results[0]["match_source"] == "project"


@pytest.mark.xfail(strict=True, reason="no FTS triggers yet")
def test_fts_triggers_exist_after_all_migrations(app):
    rows = app.db.fetchall("SELECT name FROM sqlite_master WHERE type = 'trigger';")
    assert {row["name"] for row in rows} >= _FTS_TRIGGERS


@pytest.mark.xfail(strict=True, reason="no FTS table to backfill yet")
def test_migration_006_backfills_existing_entries(tmp_path):
    partial = tmp_path / "migrations_until_005"
    partial.mkdir()
    for sql in sorted(Config().migrations_dir.glob("*.sql")):
        if sql.stem < "006":
            shutil.copy(sql, partial / sql.name)
    old = PIEApp(_config(tmp_path, migrations_dir=partial))
    old.add_entry("Entrada criada antes do indice FTS")
    old.add_entry("Outra entrada antiga sobre acentuação")
    old.close()

    db = Database(_config(tmp_path))
    db.run_migrations()
    count = db.fetchone("SELECT COUNT(*) AS n FROM entries_fts;")["n"]
    db.close()

    assert count == 2


@pytest.mark.xfail(strict=True, reason="rebuild_search_index does not exist yet")
def test_rebuild_search_index_restores_rows(app):
    created = app.add_entry("Indice de busca reconstruido")
    app.db.execute("DELETE FROM entries_fts;")
    app.db.commit()

    assert app.rebuild_search_index() == 1
    assert created["structured_entry_id"] in _ids(app.search_entries("reconstruido"))


def test_search_falls_back_to_substring(app):
    created = app.add_entry("Ajustar o pipeline de ingestao")

    assert created["structured_entry_id"] in _ids(app.search_entries("ipelin"))


def test_search_query_with_fts_operators_does_not_fail(app):
    app.add_entry("foo bar NEAR baz")

    for query in ['foo" OR NEAR(', "-foo", "foo:bar", "*", '"""', "^foo"]:
        app.search_entries(query)


def test_search_excludes_soft_deleted_entries(app):
    created = app.add_entry("Entrada apagada sobre criptografia")
    app.delete_entry(created["structured_entry_id"])

    assert created["structured_entry_id"] not in _ids(app.search_entries("criptografia"))


def test_search_prefix_matches_last_term(app):
    created = app.add_entry("Planejamento do projeto homelab")

    assert created["structured_entry_id"] in _ids(app.search_entries("planejam"))


def test_search_does_not_write_to_database(app, tmp_path):
    app.add_entry("Nota para conferir escrita na busca")
    before = sqlite3.connect(tmp_path / "pie.db").execute("SELECT COUNT(*) FROM audit_logs;").fetchone()[0]

    app.search_entries("conferir")

    after = sqlite3.connect(tmp_path / "pie.db").execute("SELECT COUNT(*) FROM audit_logs;").fetchone()[0]
    assert before == after
