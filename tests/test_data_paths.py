"""Data paths must stay valid when the working directory changes."""

from pathlib import Path

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp


def _make_app() -> PIEApp:
    return PIEApp(Config(extractor_backend="fake"))


@pytest.mark.xfail(strict=True, reason="generated_files.path is stored relative to the CWD")
def test_purge_removes_note_after_cwd_change(monkeypatch, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.setenv("PIE_DATABASE_PATH", str(tmp_path / "pie.db"))
    monkeypatch.setenv("PIE_NOTES_DIR", "notes")

    monkeypatch.chdir(first)
    app = _make_app()
    created = app.add_entry("Nota que deve sumir do disco no purge")
    note_path = (first / "notes" / f"{created['structured_entry_id']}.md").resolve()
    assert note_path.exists()
    app.delete_entry(created["structured_entry_id"])
    app.close()

    monkeypatch.chdir(second)
    app = _make_app()
    result = app.purge_deleted(days_old=0)
    app.close()

    assert result["count"] == 1
    assert not note_path.exists()


@pytest.mark.xfail(strict=True, reason="purge unlinks legacy relative paths against the CWD")
def test_purge_handles_legacy_relative_note_paths(monkeypatch, tmp_path):
    notes_dir = tmp_path / "data" / "notes"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    app = PIEApp(Config(database_path=tmp_path / "data" / "pie.db", notes_dir=notes_dir, extractor_backend="fake"))
    created = app.add_entry("Registro antigo com caminho relativo")
    note_path = notes_dir / f"{created['structured_entry_id']}.md"
    app.db.execute(
        "UPDATE generated_files SET path = ? WHERE raw_entry_id = ?;",
        (str(Path("notes") / note_path.name), created["entry_id"]),
    )
    app.db.commit()
    app.delete_entry(created["structured_entry_id"])

    monkeypatch.chdir(elsewhere)
    app.purge_deleted(days_old=0)
    app.close()

    assert not note_path.exists()


@pytest.mark.xfail(strict=True, reason="relative settings stay relative to the CWD")
def test_relative_settings_resolve_to_absolute_paths(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    cfg = Config()
    assert cfg.database_path == tmp_path / "pie.db"
    assert cfg.database_path.is_absolute()
    assert "PIE_DATABASE_PATH" in cfg.cwd_relative_settings
