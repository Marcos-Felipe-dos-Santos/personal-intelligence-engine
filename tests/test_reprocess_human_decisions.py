"""Reprocessing must not undo human curation or add-time overrides."""

import json

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.domain.schemas import ExtractionResult
from personal_intelligence_engine.app.domain.types import EntryType
from personal_intelligence_engine.app.main import PIEApp

_EXTRACT = "personal_intelligence_engine.app.adapters.fake_extractor.FakeExtractor.extract"


@pytest.fixture
def app(tmp_path):
    application = PIEApp(
        Config(
            database_path=tmp_path / "pie.db",
            notes_dir=tmp_path / "notes",
            reports_dir=tmp_path / "reports",
            extractor_backend="fake",
        )
    )
    yield application
    application.close()


def _extractor_returns(monkeypatch, **fields) -> None:
    values = {
        "entry_type": EntryType.GENERAL_NOTE,
        "project": None,
        "summary": "Resumo do extrator",
        "confidence": 0.95,
        "tags": ["extrator"],
    }
    values.update(fields)
    monkeypatch.setattr(_EXTRACT, lambda self, content: ExtractionResult(**values))


def _row(app, structured_id: str) -> dict:
    row = app.db.fetchone("SELECT * FROM structured_entries WHERE id = ?;", (structured_id,))
    data = dict(row)
    data["tags"] = json.loads(data["structured_json"]).get("tags", [])
    return data


@pytest.mark.xfail(strict=True, reason="reprocess overwrites human edits")
def test_reprocess_preserves_user_edited_summary(app, monkeypatch):
    created = app.add_entry("Decidi usar SQLite como fonte de verdade")
    sid = created["structured_entry_id"]
    app.edit_review_entry(sid, summary="Decisão: SQLite é a fonte de verdade")

    _extractor_returns(monkeypatch)
    app.reprocess_entry(sid, dry_run=False)

    assert _row(app, sid)["summary"] == "Decisão: SQLite é a fonte de verdade"


@pytest.mark.xfail(strict=True, reason="add-time overrides are not persisted")
def test_reprocess_reapplies_add_overrides(app, monkeypatch):
    created = app.add_entry("Registrar arquitetura", project="PIE", entry_type="decision", tags=["arq"])
    sid = created["structured_entry_id"]

    _extractor_returns(monkeypatch)
    app.reprocess_entry(sid, dry_run=False)

    row = _row(app, sid)
    assert row["project"] == "PIE"
    assert row["entry_type"] == "decision"
    assert "arq" in row["tags"]
    assert row["summary"] == "Resumo do extrator"


@pytest.mark.xfail(strict=True, reason="reprocess recomputes validation after human approval")
def test_reprocess_keeps_human_approval(app, monkeypatch):
    created = app.add_entry("Nota aprovada manualmente")
    sid = created["structured_entry_id"]
    app.approve_review_entry(sid)

    _extractor_returns(monkeypatch, confidence=0.30)
    app.reprocess_entry(sid, dry_run=False)

    assert _row(app, sid)["validation_status"] == "valid"


@pytest.mark.xfail(strict=True, reason="reprocess recomputes validation after human rejection")
def test_reprocess_keeps_human_rejection(app, monkeypatch):
    created = app.add_entry("Nota rejeitada manualmente")
    sid = created["structured_entry_id"]
    app.reject_review_entry(sid)

    _extractor_returns(monkeypatch, confidence=0.95)
    app.reprocess_entry(sid, dry_run=False)

    assert _row(app, sid)["validation_status"] == "invalid"


@pytest.mark.xfail(strict=True, reason="retry drops add-time overrides")
def test_retry_applies_add_overrides(app, monkeypatch):
    def failing_extract(self, content):
        raise RuntimeError("extractor offline")

    monkeypatch.setattr(_EXTRACT, failing_extract)
    with pytest.raises(RuntimeError):
        app.add_entry("Texto preservado para retry", project="PIE", tags=["arq"])
    raw_id = app.db.fetchone("SELECT id FROM raw_entries WHERE status = 'error';")["id"]

    _extractor_returns(monkeypatch)
    result = app.retry_raw_entry(raw_id)

    row = _row(app, result["structured_entry_id"])
    assert row["project"] == "PIE"
    assert "arq" in row["tags"]


@pytest.mark.xfail(strict=True, reason="reprocess overwrites project of entries created before overrides were stored")
def test_reprocess_legacy_entry_keeps_current_project_and_tags(app, monkeypatch):
    created = app.add_entry("Entrada antiga", project="PIE", tags=["arq"])
    sid = created["structured_entry_id"]
    app.db.execute("UPDATE raw_entries SET metadata_json = NULL WHERE id = ?;", (created["entry_id"],))
    app.db.commit()

    _extractor_returns(monkeypatch)
    app.reprocess_entry(sid, dry_run=False)

    row = _row(app, sid)
    assert row["project"] == "PIE"
    assert "arq" in row["tags"]


@pytest.mark.xfail(strict=True, reason="dry run does not report preserved fields")
def test_reprocess_dry_run_reports_preserved_fields(app, monkeypatch):
    created = app.add_entry("Decidi usar SQLite", project="PIE")
    sid = created["structured_entry_id"]
    app.edit_review_entry(sid, summary="Resumo humano")

    _extractor_returns(monkeypatch)
    result = app.reprocess_entry(sid, dry_run=True)

    assert result["preserved"] == {"project": "add_override", "summary": "human_edit"}
    assert result["comparison"]["summary"]["after"] == "Resumo humano"
