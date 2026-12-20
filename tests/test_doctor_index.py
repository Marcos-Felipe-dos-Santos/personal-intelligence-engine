"""`pie doctor` reports the document index and checks both full-text indexes."""

import re
import sqlite3

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.cli.commands import cli


@pytest.fixture
def home(monkeypatch, tmp_path):
    path = tmp_path / "home"
    monkeypatch.setenv("PIE_HOME", str(path))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    return path


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    root.mkdir()
    (root / "nota.md").write_text("# Nota\n\nBackup do servidor.\n", encoding="utf-8")
    (root / "outra.txt").write_text("Outra nota.\n", encoding="utf-8")
    return root


def test_doctor_without_index_says_so_and_creates_nothing(home):
    result = CliRunner().invoke(cli, ["doctor"])

    assert result.exit_code == 0, result.output
    assert "Document Index:" in result.output
    assert "not created yet" in result.output
    assert f"Index: {(home / 'index.db').resolve()}" in result.output
    assert not (home / "index.db").exists()
    assert not (home / "pie.db").exists()


def test_doctor_reports_index_contents_and_last_run(home, vault):
    runner = CliRunner()
    assert (
        runner.invoke(cli, ["index", "ingest", str(vault), "--source", "notas", "--stability-seconds", "0"]).exit_code
        == 0
    )

    result = runner.invoke(cli, ["doctor"])

    assert result.exit_code == 0, result.output
    assert re.search(r"Index migrations:\s+1 applied, 0 pending", result.output)
    assert re.search(r"Sources:\s+1", result.output)
    assert re.search(r"Active documents:\s+2", result.output)
    assert re.search(r"Chunks:\s+\d+", result.output)
    assert re.search(r"Last ingest:\s+\S+ notas ok", result.output)
    assert re.search(r"\[OK\] Document search index", result.output)


def test_doctor_detects_and_rebuild_repairs_document_fts_drift(home, vault):
    runner = CliRunner()
    runner.invoke(cli, ["index", "ingest", str(vault), "--source", "notas", "--stability-seconds", "0"])
    conn = sqlite3.connect(home / "index.db")
    conn.execute("DROP TRIGGER chunks_fts_au;")
    conn.execute("UPDATE chunks SET text = 'texto trocado por fora' WHERE id = (SELECT min(id) FROM chunks);")
    conn.execute("""
        CREATE TRIGGER chunks_fts_au AFTER UPDATE OF text, heading_path ON chunks
        BEGIN
            INSERT INTO chunks_fts (chunks_fts, rowid, text, heading_path) VALUES ('delete', OLD.id, OLD.text, OLD.heading_path);
            INSERT INTO chunks_fts (rowid, text, heading_path) VALUES (NEW.id, NEW.text, NEW.heading_path);
        END;
    """)
    conn.commit()
    conn.close()

    broken = runner.invoke(cli, ["doctor"])
    assert broken.exit_code == 1, broken.output
    assert "[ERROR] Document search index" in broken.output
    assert "pie index rebuild-search-index" in broken.output

    repaired = runner.invoke(cli, ["index", "rebuild-search-index"])
    assert repaired.exit_code == 0, repaired.output
    assert "chunks indexed" in repaired.output
    assert "[OK] Document search index" in runner.invoke(cli, ["doctor"]).output


def test_doctor_detects_journal_fts_drift(home):
    runner = CliRunner()
    assert runner.invoke(cli, ["add", "Primeira nota do diário"]).exit_code == 0
    assert "[OK] Journal search index" in runner.invoke(cli, ["doctor"]).output

    conn = sqlite3.connect(home / "pie.db")
    conn.execute("DELETE FROM entries_fts;")
    conn.commit()
    conn.close()

    broken = runner.invoke(cli, ["doctor"])
    assert broken.exit_code == 1, broken.output
    assert "[ERROR] Journal search index" in broken.output
    assert "pie entries rebuild-search-index" in broken.output


def test_doctor_does_not_apply_pending_index_migrations(home, vault):
    runner = CliRunner()
    runner.invoke(cli, ["index", "ingest", str(vault), "--source", "notas", "--stability-seconds", "0"])
    conn = sqlite3.connect(home / "index.db")
    conn.execute("DELETE FROM schema_migrations;")
    conn.commit()
    conn.close()

    result = runner.invoke(cli, ["doctor"])

    assert re.search(r"Index migrations:\s+0 applied, 1 pending", result.output)
    conn = sqlite3.connect(home / "index.db")
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations;").fetchone()[0] == 0
    conn.close()


def test_doctor_reports_busy_database_as_not_checked(home, vault, monkeypatch):
    from personal_intelligence_engine.app.repositories.entries_repository import EntriesRepository
    from personal_intelligence_engine.index import health

    runner = CliRunner()
    runner.invoke(cli, ["add", "Entrada qualquer"])
    runner.invoke(cli, ["index", "ingest", str(vault), "--source", "notas", "--stability-seconds", "0"])

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(health, "check_fts", locked)
    monkeypatch.setattr(EntriesRepository, "search_index_problem", locked)

    result = runner.invoke(cli, ["doctor"])

    assert result.exit_code == 0, result.output
    assert "[WARNING] Document search index not checked: database is locked" in result.output
    assert "[WARNING] Journal search index not checked: database is locked" in result.output
    assert "rebuild-search-index" not in result.output
