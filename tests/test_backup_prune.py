"""Backup retention: keep the newest N backups, touch nothing else in the folder."""

import os

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.cli.commands import cli
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp

pytestmark = pytest.mark.xfail(reason="backup retention not implemented yet (PR 18)", strict=True)


def _make_backups(folder, stamps):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for stamp in stamps:
        path = folder / f"pie-backup-{stamp}.sqlite3"
        path.write_bytes(b"x")
        paths.append(path)
    return paths


STAMPS = [f"2026-12-{day:02d}T030000" for day in range(1, 6)]


@pytest.fixture
def app(tmp_path):
    application = PIEApp(Config(pie_home=tmp_path / "home", extractor_backend="fake"))
    yield application
    application.close()


def test_backup_prune_keeps_newest_n(app):
    folder = app.config.backup_dir
    backups = _make_backups(folder, STAMPS)
    other = folder / "notas.txt"
    other.write_text("não é backup", encoding="utf-8")
    lookalike = folder / "pie-backup-manual.sqlite3"
    lookalike.write_bytes(b"x")

    removed = app.prune_backups(keep=2)

    assert sorted(removed) == sorted(str(p) for p in backups[:3])
    assert [p.exists() for p in backups] == [False, False, False, True, True]
    assert other.exists()
    assert lookalike.exists()


def test_backup_prune_rejects_keep_below_one(app):
    with pytest.raises(ValueError, match="keep"):
        app.prune_backups(keep=0)


def test_backup_prune_without_folder_removes_nothing(app):
    assert app.prune_backups(keep=3) == []


@pytest.mark.skipif(os.name != "posix", reason="symlinks need privileges on Windows")
def test_backup_prune_ignores_symlinks(app, tmp_path):
    folder = app.config.backup_dir
    _make_backups(folder, STAMPS[:2])
    target = tmp_path / "fora.sqlite3"
    target.write_bytes(b"x")
    (folder / "pie-backup-2026-11-01T000000.sqlite3").symlink_to(target)

    app.prune_backups(keep=1)

    assert target.exists()
    assert (folder / "pie-backup-2026-11-01T000000.sqlite3").is_symlink()


def test_cli_backup_create_keep_and_prune(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("PIE_HOME", str(home))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    runner = CliRunner()
    assert runner.invoke(cli, ["add", "Nota para ter banco"]).exit_code == 0
    _make_backups(home / "backups", STAMPS)

    created = runner.invoke(cli, ["backup", "create", "--keep", "3"])
    assert created.exit_code == 0, created.output
    assert "Removed 3 old backups" in created.output
    assert len(list((home / "backups").glob("pie-backup-*.sqlite3"))) == 3

    refused = runner.invoke(cli, ["backup", "prune", "--keep", "1"], input="n\n")
    assert refused.exit_code != 0
    assert len(list((home / "backups").glob("pie-backup-*.sqlite3"))) == 3

    pruned = runner.invoke(cli, ["backup", "prune", "--keep", "1", "--yes"])
    assert pruned.exit_code == 0, pruned.output
    assert "Removed 2 old backups" in pruned.output
    assert len(list((home / "backups").glob("pie-backup-*.sqlite3"))) == 1
