"""An entry can have several types and life areas; corrections to them survive reprocessing."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp

pytestmark = pytest.mark.xfail(strict=True, reason="an entry has a single type and no life areas")

DEFAULT_AREAS = {"saude", "trabalho", "estudos", "financas", "pessoas", "casa", "lazer", "projetos"}


def _config(home, **overrides) -> Config:
    return Config(pie_home=home, extractor_backend="fake", **overrides)


@pytest.fixture
def app(tmp_path):
    application = PIEApp(_config(tmp_path / "home"))
    yield application
    application.close()


class StubExtractor:
    """Extractor whose answer the test controls, like an LLM that changes its mind."""

    def __init__(self, **answer):
        self.answer = answer

    def extract(self, content):
        from personal_intelligence_engine.app.domain.schemas import ExtractionResult

        return ExtractionResult(**{"summary": content[:80], "confidence": 0.9, **self.answer})


def _use(app, **answer):
    app.extraction._extractor = StubExtractor(**answer)


def _payload(app, entry_id):
    return json.loads(app.get_entry_detail(entry_id)["structured_json"])


def test_extraction_result_keeps_the_main_type_first():
    from personal_intelligence_engine.app.domain.schemas import ExtractionResult

    result = ExtractionResult(types=["idea", "decision", "idea", "log", "problem"], summary="x", confidence=0.9)
    assert result.entry_type.value == "idea"
    assert [t.value for t in result.types] == ["idea", "decision", "log"]

    # The old contract (a single entry_type) still works, and the main type cannot drift from the list.
    single = ExtractionResult(entry_type="log", summary="x", confidence=0.9)
    assert [t.value for t in single.types] == ["log"]
    changed = result.model_copy(update={"entry_type": single.entry_type})
    assert [t.value for t in changed.types][0] == "log"


def test_default_areas_exist_and_can_be_edited(app):
    assert {area["id"] for area in app.areas.list()} == DEFAULT_AREAS

    created = app.areas.add("Vida social e família", description="encontros")
    assert created["id"] == "vida-social-e-fa"
    app.areas.rename("saude", "Bem-estar")
    app.areas.archive("lazer")

    areas = {area["id"]: area["name"] for area in app.areas.list()}
    assert areas["saude"] == "Bem-estar"
    assert "lazer" not in areas
    with pytest.raises(ValueError, match="already"):
        app.areas.add("bem-estar")
    changes = app.db.fetchall("SELECT method FROM audit_logs WHERE action = 'area_changed' ORDER BY rowid;")
    assert [row["method"] for row in changes] == ["add:vida-social-e-fa", "rename:saude", "archive:lazer"]


def test_entry_with_several_types_and_areas(app):
    created = app.add_entry(
        "Decidi correr três vezes por semana; preciso comprar um tênis",
        types=["decision", "candidate_task"],
        areas=["Saúde", "financas"],
    )

    detail = app.get_entry_detail(created["structured_entry_id"])
    assert detail["entry_type"] == "decision"
    assert detail["types"] == ["decision", "candidate_task"]
    assert detail["areas"] == ["saude", "financas"]
    note = Path(created["note_path"]).read_text(encoding="utf-8")
    assert "types: [decision, candidate_task]" in note
    assert "areas: [saude, financas]" in note


def test_unknown_area_is_refused_from_the_user_and_dropped_from_the_ai(app):
    with pytest.raises(ValueError, match="astrologia"):
        app.add_entry("Mapa astral", areas=["astrologia"])
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM raw_entries;")["n"] == 0

    _use(app, entry_type="log", areas=["Saúde", "astrologia"])
    created = app.add_entry("Dormi bem")
    payload = _payload(app, created["structured_entry_id"])
    assert payload["areas"] == ["saude"]
    assert payload["extra"]["unknown_areas"] == ["astrologia"]


def test_filters_and_reports_see_secondary_types(app):
    created = app.add_entry("Trocar o roteador", types=["decision", "candidate_task"], areas=["casa"], project="rede")
    app.add_entry("Outra coisa", types=["log"], areas=["lazer"])
    entry_id = created["structured_entry_id"]

    assert [e["structured_entry_id"] for e in app.list_entries(entry_type="candidate_task")] == [entry_id]
    assert [e["structured_entry_id"] for e in app.list_entries(area="casa")] == [entry_id]
    assert [e["structured_entry_id"] for e in app.search_entries("roteador", entry_type="candidate_task")] == [entry_id]
    assert app.search_entries("roteador", area="lazer") == []

    tasks = Path(app.generate_tasks_report()["file_path"]).read_text(encoding="utf-8")
    decisions = Path(app.generate_decisions_report()["file_path"]).read_text(encoding="utf-8")
    project = Path(app.generate_project_report("rede")["file_path"]).read_text(encoding="utf-8")
    assert entry_id in tasks
    assert entry_id in decisions
    assert "No candidate tasks recorded." not in project
    assert "| casa | 1 |" in project


def test_search_finds_entries_by_area(app):
    created = app.add_entry("Marquei o dentista", types=["log"], areas=["saude"])

    assert [e["structured_entry_id"] for e in app.search_entries("saúde")] == [created["structured_entry_id"]]
    app.areas.rename("saude", "Bem-estar")
    assert [e["structured_entry_id"] for e in app.search_entries("estar")] == [created["structured_entry_id"]]


def test_corrections_survive_reprocessing(app):
    _use(app, entry_type="log", areas=["casa"], tags=["ia"])
    entry_id = app.add_entry("Consulta com o nutricionista")["structured_entry_id"]

    edited = app.edit_review_entry(entry_id, types=["decision", "reference"], areas=["saude"], tags=["consulta"])
    assert {"types", "areas", "tags"} <= set(edited["changed_fields"])

    _use(app, entry_type="idea", areas=["lazer", "casa"], tags=["outra"])
    result = app.reprocess.reprocess_entry(entry_id, dry_run=False)

    detail = app.get_entry_detail(entry_id)
    assert detail["types"] == ["decision", "reference"]
    assert detail["areas"] == ["saude"]
    assert detail["tags"] == ["consulta"]
    assert {"areas", "tags"} <= set(result["preserved"])


def test_add_time_choices_survive_reprocessing(app):
    entry_id = app.add_entry("Aula de violão", types=["log", "idea"], areas=["estudos"])["structured_entry_id"]

    _use(app, entry_type="problem", types=["problem", "review"], areas=["lazer"])
    app.reprocess.reprocess_entry(entry_id, dry_run=False)

    detail = app.get_entry_detail(entry_id)
    assert (detail["types"], detail["areas"]) == (["log", "idea"], ["estudos"])


def test_edit_can_clear_areas_and_tags(app):
    entry_id = app.add_entry("Nota", types=["log"], areas=["casa"], tags=["x"])["structured_entry_id"]

    app.edit_review_entry(entry_id, areas=[], tags=[])

    detail = app.get_entry_detail(entry_id)
    assert (detail["areas"], detail["tags"]) == ([], [])


def test_migration_keeps_old_entries_and_audit_indexes(tmp_path):
    home = tmp_path / "home"
    partial = tmp_path / "until_007"
    partial.mkdir()
    for sql in Config().migrations_dir.glob("*.sql"):
        if sql.stem < "008":
            shutil.copy(sql, partial / sql.name)
    # A database written by the previous version: payload without types or areas.
    from personal_intelligence_engine.app.repositories.database import Database

    old = Database(_config(home, migrations_dir=partial))
    old.run_migrations()
    old.execute(
        "INSERT INTO raw_entries (id, content, source, status, content_hash) VALUES ('r', 'Comprei pão', 'cli', "
        "'processed', ?);",
        ("0" * 64,),
    )
    old.execute(
        "INSERT INTO structured_entries (id, raw_entry_id, entry_type, summary, confidence, structured_json) "
        "VALUES ('s', 'r', 'log', 'Comprei pão', 0.9, '{\"entry_type\": \"log\", \"tags\": [\"padaria\"]}');"
    )
    old.execute("INSERT INTO audit_logs (id, raw_entry_id, action, actor, status) VALUES ('a', 'r', 'entry_created', 'system', 'success');")
    old.commit()
    old.close()

    app = PIEApp(_config(home))
    try:
        detail = app.get_entry_detail("s")
        assert (detail["types"], detail["areas"]) == (["log"], [])
        assert [e["structured_entry_id"] for e in app.search_entries("padaria")] == ["s"]
        assert app.db.fetchone("SELECT action FROM audit_logs WHERE id = 'a';")["action"] == "entry_created"
        indexes = {row["name"] for row in app.db.fetchall("SELECT name FROM sqlite_master WHERE type = 'index';")}
        assert "ix_audit_logs_raw_entry_id" in indexes
        assert app.entries_repo.search_index_problem() is None
    finally:
        app.close()


def test_cli_types_areas_and_export(monkeypatch, tmp_path):
    from personal_intelligence_engine.app.cli.commands import cli

    home = tmp_path / "home"
    monkeypatch.setenv("PIE_HOME", str(home))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    runner = CliRunner()

    def run(*args):
        result = runner.invoke(cli, list(args))
        assert result.exit_code == 0, result.output
        return result.output

    added = run("add", "Trocar o roteador", "--type", "decision", "--type", "candidate_task", "--area", "casa")
    assert "decision, candidate_task" in added
    assert "casa" in added
    entry_id = next(line.split()[-1] for line in added.splitlines() if "Structured ID" in line)
    run("review", "edit", entry_id, "--area", "projetos", "--area", "casa", "--tag", "rede")
    shown = run("entries", "show", entry_id)
    assert "projetos, casa" in shown
    assert entry_id in run("entries", "list", "--area", "projetos")
    assert entry_id in run("search", "roteador", "--area", "casa")
    assert "saude" in run("areas", "list")
    run("areas", "add", "Viagens")
    assert "viagens" in run("areas", "list")

    run("export", "json")
    exported = json.loads(next((home / "exports").glob("*.json")).read_text(encoding="utf-8"))
    assert "viagens" in {area["id"] for area in exported["areas"]}
    conn = sqlite3.connect(home / "pie.db")
    assert json.loads(conn.execute("SELECT structured_json FROM structured_entries;").fetchone()[0])["areas"] == [
        "projetos",
        "casa",
    ]
    conn.close()


def test_mcp_diary_tools_show_and_filter_types_and_areas(app):
    from personal_intelligence_engine.mcp_server.tools import PIETools, ToolInputError

    entry_id = app.add_entry("Trocar o roteador", types=["decision", "candidate_task"], areas=["casa"])[
        "structured_entry_id"
    ]
    tools = PIETools.open(app.config)

    listed = tools.list_entries(area="casa", entry_type="candidate_task")["entries"]
    assert [(e["structured_entry_id"], e["types"], e["areas"]) for e in listed] == [
        (entry_id, ["decision", "candidate_task"], ["casa"])
    ]
    assert tools.search_memory("roteador", area="casa")["entries"][0]["areas"] == ["casa"]
    assert tools.search_memory("roteador", area="saude")["entries"] == []
    assert tools.get_entry(entry_id)["types"] == ["decision", "candidate_task"]
    with pytest.raises(ToolInputError, match="area"):
        tools.list_entries(area="astrologia")
