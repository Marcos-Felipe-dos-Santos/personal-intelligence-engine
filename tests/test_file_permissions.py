"""Personal data files must be readable by the owner only."""

import os
import sqlite3
import stat

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.cli import commands
from personal_intelligence_engine.app.cli.commands import cli
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.storage.filesystem import apply_private_umask

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")


@pytest.fixture
def restore_umask():
    previous = os.umask(0o022)
    yield
    os.umask(previous)


def _current_umask() -> int:
    value = os.umask(0)
    os.umask(value)
    return value


def _configure(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")


def test_cli_applies_private_umask(monkeypatch, tmp_path, restore_umask):
    calls = []
    monkeypatch.setattr(commands, "apply_private_umask", lambda: calls.append(True))
    _configure(monkeypatch, tmp_path)

    result = CliRunner().invoke(cli, ["doctor"])

    assert result.exit_code == 0, result.output
    assert calls == [True]


@posix_only
def test_apply_private_umask_sets_077(restore_umask):
    apply_private_umask()
    assert _current_umask() == 0o077


@posix_only
def test_generated_artifacts_are_owner_only(monkeypatch, tmp_path, restore_umask):
    _configure(monkeypatch, tmp_path)
    runner = CliRunner()
    assert runner.invoke(cli, ["add", "Registro privado para teste de permissao"]).exit_code == 0
    assert runner.invoke(cli, ["backup", "create"]).exit_code == 0
    assert runner.invoke(cli, ["export", "json"]).exit_code == 0
    assert runner.invoke(cli, ["report", "tasks"]).exit_code == 0

    home = tmp_path / "home"
    files = [home / "pie.db", *home.glob("backups/*"), *home.glob("exports/*"), *home.glob("reports/*")]
    files += list(home.glob("notes/*.md"))
    assert len(files) >= 5
    for path in files:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path


@posix_only
def test_existing_database_is_tightened_on_open(tmp_path, restore_umask):
    db_path = tmp_path / "pie.db"
    sqlite3.connect(db_path).close()
    db_path.chmod(0o644)

    db = Database(Config(database_path=db_path))
    db.execute("SELECT 1;")
    db.close()

    assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
