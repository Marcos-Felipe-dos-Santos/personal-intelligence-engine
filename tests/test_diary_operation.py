"""Running the diary and the brain on a server: separation, health and concurrency."""

import configparser
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.cli.commands import cli
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp

_REPO_ROOT = Path(__file__).resolve().parents[1]
SYSTEMD = _REPO_ROOT / "deploy" / "systemd"


@pytest.fixture
def home(monkeypatch, tmp_path):
    path = tmp_path / "home"
    monkeypatch.setenv("PIE_HOME", str(path))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    return path


@pytest.mark.xfail(strict=True, reason="the diary's notes can be indexed into the second brain")
@pytest.mark.parametrize("folder", ["notes", "notes/2026", "reports", "exports", "backups", "."])
def test_diary_folders_cannot_be_indexed(home, folder):
    app = PIEApp()
    app.add_entry("privado: coisa minha")
    app.close()
    target = home / folder
    target.mkdir(parents=True, exist_ok=True)

    result = CliRunner().invoke(cli, ["index", "ingest", str(target), "--source", "x"])

    assert result.exit_code != 0
    assert "diary" in result.output
    assert not (home / "index.db").exists()


def test_other_folders_inside_pie_home_can_be_indexed(home):
    (home / "brain").mkdir(parents=True)
    (home / "brain" / "a.md").write_text("# A\n\nTexto.\n", encoding="utf-8")

    args = ["index", "ingest", str(home / "brain"), "--source", "brain", "--stability-seconds", "0"]
    assert CliRunner().invoke(cli, args).exit_code == 0


@pytest.mark.xfail(strict=True, reason="dependency folders of code projects are indexed")
def test_dependency_folders_are_not_indexed(tmp_path):
    from personal_intelligence_engine.index.sources.folder import scan_folder

    for rel in ("app/README.md", "app/docs/uso.md", "app/node_modules/lib/README.md", "app/venv/x.md",
                "app/lib/site-packages/pkg/README.md", "app/__pycache__/x.txt"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("texto", encoding="utf-8")

    assert set(scan_folder(tmp_path, stability_seconds=0).files) == {"app/README.md", "app/docs/uso.md"}


@pytest.mark.xfail(strict=True, reason="pie doctor does not know the queue nor the bot")
def test_doctor_shows_the_queue_and_a_silent_bot(home):
    app = PIEApp()
    now = datetime.now(UTC)
    app.captures.capture("segredo", channel="telegram", external_id="7:1", now=now - timedelta(hours=2))
    app.captures_repo.channel_ok("telegram", now)
    app.close()
    runner = CliRunner()

    fine = runner.invoke(cli, ["doctor"])
    assert fine.exit_code == 0, fine.output
    assert "Waiting to be categorized: 1" in fine.output
    assert "[OK] telegram" in fine.output
    assert "segredo" not in fine.output

    app = PIEApp()
    app.captures_repo.channel_ok("telegram", now - timedelta(hours=13))
    app.captures_repo.channel_error("telegram", "offline", now)
    app.close()
    silent = runner.invoke(cli, ["doctor"])
    assert silent.exit_code != 0
    assert "[ERROR] telegram" in silent.output
    assert "24 hours" in silent.output
    assert "offline" in silent.output


@pytest.mark.xfail(strict=True, reason="there are no units for the bot")
def test_long_running_units_are_hardened():
    for name, writes in (("pie-bot.service", True), ("pie-llm.service", False)):
        parser = configparser.ConfigParser(strict=False, interpolation=None)
        parser.optionxform = str
        assert parser.read(SYSTEMD / name, encoding="utf-8"), name
        service = parser["Service"]
        assert service["Restart"] == "always"
        assert service["UMask"] == "0077"
        assert service["NoNewPrivileges"] == "true"
        assert service["ProtectSystem"] == "strict"
        assert "MemoryMax" in service
        assert ("ReadWritePaths" in service) is writes
        assert parser["Install"]["WantedBy"] == "multi-user.target"
        text = (SYSTEMD / name).read_text(encoding="utf-8")
        assert "TOKEN=" not in text
    llm = (SYSTEMD / "pie-llm.service").read_text(encoding="utf-8")
    assert "--host 127.0.0.1" in llm
    assert "IPAddressDeny=any" in llm


@pytest.mark.xfail(strict=True, reason="the guide does not cover the bot")
def test_guide_covers_the_bot_updates_and_project_docs():
    guide = (_REPO_ROOT / "docs" / "deploy-homelab.md").read_text(encoding="utf-8")
    for needle in ("pie bot whoami", "claude setup-token", "pie-bot.service", "systemctl stop pie-bot", ".stignore", "!*.md"):
        assert needle in guide, needle


def test_ingest_mcp_bot_and_cli_at_the_same_time(home, tmp_path):
    """Everything the server runs, writing to the same databases together."""
    from personal_intelligence_engine.index.database import open_index_database
    from personal_intelligence_engine.index.ingest import ingest_folder
    from personal_intelligence_engine.mcp_server.tools import PIETools

    config = Config()
    PIEApp(config).close()
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "0.md").write_text("# Nota 0\n\nRoteador.\n", encoding="utf-8")
    index = open_index_database(config.index_database_path)
    index.run_migrations()
    ingest_folder(index, docs, source_name="docs", stability_seconds=0)
    index.close()
    errors = []
    start = threading.Barrier(5)

    def run(work):
        try:
            start.wait()
            work()
        except Exception as exc:
            errors.append(repr(exc))

    def ingest():
        db = open_index_database(config.index_database_path)
        for i in range(1, 11):
            (docs / f"{i}.md").write_text(f"# Nota {i}\n\nRoteador {i}.\n", encoding="utf-8")
            ingest_folder(db, docs, source_name="docs", stability_seconds=0)
        db.close()

    def serve():
        tools = PIETools.open(config)
        for _ in range(15):
            tools.search_docs("roteador")
            tools.search_memory("nota")

    def receive():
        app = PIEApp(config)
        for i in range(15):
            app.captures.capture(f"Nota do chat {i}", channel="telegram", external_id=f"7:{i}")
        app.close()

    def categorize():
        app = PIEApp(config)
        done = 0
        while done < 15 and not errors:
            done += app.queue.process_next() is not None
        app.close()

    def add():
        app = PIEApp(config)
        for i in range(15):
            app.add_entry(f"Nota da linha de comando {i}")
        app.close()

    threads = [threading.Thread(target=run, args=(work,)) for work in (ingest, serve, receive, categorize, add)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    app = PIEApp(config)
    try:
        assert app.db.fetchone("SELECT COUNT(*) AS n FROM structured_entries;")["n"] == 30
        assert app.db.fetchone("SELECT COUNT(*) AS n FROM mcp_access_log;")["n"] == 30
        assert app.entries_repo.search_index_problem() is None
    finally:
        app.close()
