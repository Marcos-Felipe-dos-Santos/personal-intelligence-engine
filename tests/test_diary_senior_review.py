"""Defects reproduced by the senior review of the Telegram diary."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.cli.commands import cli
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.domain.errors import ExtractorError
from personal_intelligence_engine.app.domain.schemas import ExtractionResult
from personal_intelligence_engine.app.main import PIEApp
from tests.fake_telegram import ME, FakeTelegram


class Remote:
    """Stands for Claude: records every text that would leave the machine."""

    method, model_name, prompt_version, remote = "claude", "haiku", "v", True

    def __init__(self, error=None, during=None, **answer):
        self.seen, self.error, self.during, self.answer = [], error, during, answer

    def extract(self, content):
        self.seen.append(content)
        if self.during:
            self.during()
        if self.error:
            raise self.error
        return ExtractionResult(**{"entry_type": "log", "summary": "resumo", "confidence": 0.9, **self.answer})


@pytest.fixture
def app(tmp_path):
    application = PIEApp(Config(pie_home=tmp_path / "home", extractor_backend="fake"))
    yield application
    application.close()


@pytest.fixture
def remote(app):
    app.extraction._extractor = Remote()
    return app.extraction._extractor


@pytest.fixture
def bot(app):
    from personal_intelligence_engine.telegram_bot.receiver import Receiver
    from personal_intelligence_engine.telegram_bot.worker import Worker

    telegram = FakeTelegram()
    receiver, worker = Receiver(telegram, app, allowed_user_id=ME), Worker(telegram, app)

    def run(categorize=True):
        receiver.poll_once()
        while categorize and worker.step():
            pass
        return telegram

    telegram.run = run
    return telegram


def test_the_rest_of_a_split_private_message_is_private(app, bot, remote):
    bot.message("privado: " + "a" * 4087, date=1000)
    bot.message("b" * 4096, date=1000)
    bot.message("fim do segredo", date=1001)
    bot.message("outra coisa", date=2000)
    bot.run()

    assert remote.seen == ["outra coisa"]


def test_private_alone_covers_the_next_message(app, bot, remote):
    bot.message("privado:", date=1000)
    bot.run()
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM raw_entries;")["n"] == 0
    bot.message("consulta amanhã", date=1030)
    bot.message("comprar pão", date=1040)
    bot.run()

    assert remote.seen == ["comprar pão"]


def test_editing_to_private_protects_a_waiting_message(app, bot, remote):
    bot.message("consulta amanhã", message_id=50)
    bot.run(categorize=False)
    bot.edited("privado: consulta amanhã", message_id=50)
    bot.run()

    assert remote.seen == []
    assert any("privad" in message["text"].lower() for message in bot.sent)


@pytest.mark.parametrize("text", ["é privado: x", "privadas: x", "privados x"])
def test_other_spellings_of_private(text):
    from personal_intelligence_engine.app.services.curation import is_private_text

    assert is_private_text(text)


def test_reprocess_does_not_undo_a_concurrent_correction(app, tmp_path):
    entry_id = app.add_entry("Nota", project="Antigo")["structured_entry_id"]
    other = PIEApp(app.config)
    app.extraction._extractor = Remote(during=lambda: other.edit_review_entry(entry_id, project="Corrigido"))
    try:
        with pytest.raises(ValueError, match="changed"):
            app.reprocess.reprocess_entry(entry_id, dry_run=False)
    finally:
        other.close()

    assert app.get_entry_detail(entry_id)["project"] == "Corrigido"


def test_an_invented_project_stays_in_doubt_until_confirmed(app):
    from personal_intelligence_engine.app.adapters.categorizer import CategorizationContext, parse_answer
    from personal_intelligence_engine.app.domain.schemas import Provenance

    app.extraction._extractor = Remote(project="Inventado", extra={"doubts": ["new_project"]})
    entry_id = app.add_entry("Nota")["structured_entry_id"]
    assert app.entries_repo.known_projects() == []
    app.approve_review_entry(entry_id)
    assert app.entries_repo.known_projects() == ["Inventado"]

    answer = {"types": ["log"], "areas": [], "summary": "x", "confidence": 1, "project": "p" * 3000}
    result = parse_answer(answer, CategorizationContext(areas=[]), Provenance(method="x"), backend="X")
    assert result.project is None


def test_every_remote_attempt_is_audited(app):
    from personal_intelligence_engine.app.adapters.fake_extractor import FakeExtractor
    from personal_intelligence_engine.app.services.extraction_service import ExtractorChain

    app.extraction._extractor = ExtractorChain([Remote(error=ExtractorError("limit")), FakeExtractor()])
    entry_id = app.add_entry("Nota")["structured_entry_id"]
    app.extraction._extractor = Remote()
    app.reprocess.reprocess_entry(entry_id, dry_run=True)

    rows = app.db.fetchall(
        "SELECT method, status FROM audit_logs WHERE action = 'extraction_completed' ORDER BY rowid;"
    )
    assert [tuple(row) for row in rows] == [
        ("claude", "warning"),
        ("fake_extractor", "success"),
        ("reprocess_dry_run:claude", "success"),
    ]


def test_a_failed_manual_retry_leaves_the_item_in_the_queue(app):
    captured = app.captures.capture("Nota", channel="telegram", external_id="x")
    app.extraction._extractor = Remote(error=ExtractorError("limit"))
    with pytest.raises(ValueError):
        app.retry_raw_entry(captured.raw_entry_id)

    app.extraction._extractor = Remote()
    assert app.queue.process_next(now=datetime.now(UTC) + timedelta(hours=7)).state == "done"


def test_project_names_are_not_in_the_process_list(monkeypatch):
    from personal_intelligence_engine.app.adapters import claude_extractor
    from personal_intelligence_engine.app.adapters.categorizer import CategorizationContext

    seen = {}

    def run(arguments, **kwargs):
        seen["argv"] = arguments
        seen["prompt"] = Path(arguments[arguments.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
        raise OSError

    monkeypatch.setattr(claude_extractor.shutil, "which", lambda name: name)
    monkeypatch.setattr(claude_extractor.subprocess, "run", run)
    extractor = claude_extractor.ClaudeExtractor(
        command=["claude"], model="haiku", timeout_seconds=1,
        context=lambda: CategorizationContext(areas=[], projects=["Terapia"]),
    )
    with pytest.raises(ExtractorError):
        extractor.extract("x")
    assert not any("Terapia" in argument for argument in seen["argv"])
    assert "Terapia" in seen["prompt"]


def test_cloud_models_behind_a_local_server_are_not_local(tmp_path):
    from personal_intelligence_engine.app.adapters.extractor_factory import build_backend

    config = Config(pie_home=tmp_path, ollama_model="grande:120b-cloud", local_model="grande:cloud")
    with pytest.raises(ValueError, match="cloud"):
        build_backend("ollama", config, None)
    config.allow_remote_ollama = True
    assert build_backend("ollama", config, None).remote is True
    with pytest.raises(ValueError, match="cloud"):
        build_backend("local", config, None)


def test_evaluation_never_opens_the_real_database(monkeypatch, tmp_path):
    real = tmp_path / "real.db"
    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PIE_DATABASE_PATH", str(real))
    from personal_intelligence_engine.app.cli.commands import _evaluation_context

    _evaluation_context.cache_clear()
    assert _evaluation_context().areas
    assert not real.exists()


def test_a_diary_folder_indexed_before_is_removed(app, tmp_path, monkeypatch):
    from personal_intelligence_engine.index.database import open_index_database
    from personal_intelligence_engine.index.ingest import ingest_folder

    monkeypatch.setenv("PIE_HOME", str(app.config.pie_home))
    notes = app.config.notes_dir
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "velha.md").write_text("Texto do diario.\n", encoding="utf-8")
    db = open_index_database(app.config.index_database_path)
    db.run_migrations()
    ingest_folder(db, notes, source_name="notas", stability_seconds=0)

    refused = CliRunner().invoke(cli, ["index", "ingest", str(notes), "--source", "notas"])
    assert refused.exit_code != 0
    assert "removed" in refused.output
    assert db.fetchone("SELECT COUNT(*) AS n FROM chunks;")["n"] == 0
    db.close()


def test_old_private_entries_are_marked_by_the_migration(app):
    app.db.execute("DELETE FROM schema_migrations WHERE version LIKE '010%';")
    for key, text in (("a", "Privado: antiga"), ("b", "comum")):
        app.db.execute(
            "INSERT INTO raw_entries (id, content, source, content_hash) VALUES (?, ?, 'cli', ?);", (key, text, "0" * 64)
        )
    app.db.commit()
    app.db.run_migrations()

    rows = {r["id"]: json.loads(r["metadata_json"] or "{}") for r in app.db.fetchall("SELECT * FROM raw_entries;")}
    assert rows["a"]["private"] is True
    assert "private" not in rows["b"]


def test_project_answer_survives_a_busy_database(app, bot, monkeypatch):
    bot.message("Nota")
    bot.run()
    bot.tap("Projeto")
    bot.run()
    bot.tap("Outro")
    bot.run()
    prompt = bot.last
    real = app.edit_review_entry
    calls = []

    def busy(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(app, "edit_review_entry", busy)
    bot.message("Horta", reply_to_message={"message_id": prompt["message_id"], "text": prompt["text"]})
    with pytest.raises(sqlite3.OperationalError):
        bot.run()
    bot.run()
    assert app.entries_repo.known_projects() == ["Horta"]


def test_mcp_report_does_not_replace_the_full_one(app):
    from personal_intelligence_engine.mcp_server.tools import PIETools

    app.add_entry("privado: exame", project="rotina")
    full = app.generate_project_report("rotina")["file_path"]
    PIETools.open(app.config).report("project", project="rotina")

    with open(full, encoding="utf-8") as report:
        assert "exame" in report.read()


def test_index_remove_forgets_a_source(tmp_path, monkeypatch):
    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in ("a.md", "copia.md"):  # the second is stored as a duplicate of the first
        (docs / name).write_text("Trocar o filtro.\n", encoding="utf-8")
    runner = CliRunner()
    runner.invoke(cli, ["index", "ingest", str(docs), "--source", "docs", "--stability-seconds", "0"])
    assert "filtro" in runner.invoke(cli, ["index", "search", "filtro"]).output

    removed = runner.invoke(cli, ["index", "remove", "docs"])
    assert "2 documents" in removed.output
    assert "a.md" not in runner.invoke(cli, ["index", "search", "filtro"]).output
    assert runner.invoke(cli, ["index", "remove", "docs"]).exit_code != 0


@pytest.mark.xfail(strict=True, reason="the bot claims a late private message never left")
@pytest.mark.parametrize("fails_first", [False, True])
def test_marking_late_never_claims_the_text_stayed_home(app, bot, fails_first):
    from personal_intelligence_engine.app.adapters.fake_extractor import FakeExtractor

    app.extraction._extractor = Remote(error=ExtractorError("limit") if fails_first else None)
    bot.message("consulta amanhã", message_id=50)
    bot.run()
    for _ in range(2):  # editing again does not make it any less late
        bot.edited("privado: consulta amanhã", message_id=50)
        bot.run()
    if fails_first:
        app.extraction._extractor = FakeExtractor()
        app.db.execute("UPDATE captures SET next_attempt_at = '2000-01-01';")
        app.db.commit()
        bot.run()
    else:
        filed = next(message for message in bot.sent if message["keyboard"])
        bot.tap("Área", message=filed)
        bot.tap("Voltar", message={**filed, "keyboard": [[{"text": "Voltar", "callback_data": f"b:{_raw_id(app)}"}]]})
        bot.run()

    shown = [message["text"] for message in bot.sent]
    assert any(text.startswith("Guardei como privado") and "pode ter lido" in text for text in shown)
    assert not any("Não passou" in text for text in shown)


def _raw_id(app):
    return app.db.fetchone("SELECT id FROM raw_entries;")["id"]


@pytest.mark.xfail(strict=True, reason="a second edit makes it look late")
def test_private_from_the_start_says_it_stayed_home(app, bot, remote):
    bot.message("privado: consulta", message_id=50)
    bot.run()
    bot.edited("privado: consulta amanhã", message_id=50)
    bot.run()

    assert any("Não passou pela IA na nuvem" in message["text"] for message in bot.sent)
    assert not any("pode ter lido" in message["text"] for message in bot.sent)


@pytest.mark.xfail(strict=True, reason="the bot talks about a saved text that does not exist")
def test_editing_a_message_that_was_not_saved_says_so(app, bot):
    bot.message("privado:", message_id=50)
    bot.edited("privado: consulta amanhã", message_id=50)
    bot.run()

    assert "não foi guardada" in bot.last["text"]
