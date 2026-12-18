"""MCP access log: query text is never stored (HMAC + length only), with a 180-day retention prune."""

import os
import re
import sqlite3
import stat
from datetime import UTC, datetime, timedelta

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.cli.commands import cli
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.repositories.database import Database

pytestmark = pytest.mark.xfail(reason="MCP access log not implemented yet (PR 16)", strict=True)

SECRET_QUERY = "consulta sobre a cirurgia do meu pai"


@pytest.fixture
def config(tmp_path):
    return Config(pie_home=tmp_path / "home", extractor_backend="fake")


@pytest.fixture
def db(config):
    config.ensure_dirs()
    database = Database(config)
    database.run_migrations()
    yield database
    database.close()


def _log(config, db):
    from personal_intelligence_engine.app.services.access_log_service import AccessLog

    return AccessLog(db, config.audit_key_path)


def test_access_log_stores_hmac_not_query_text(config, db):
    log = _log(config, db)

    entry_id = log.record(
        tool="search_docs",
        query=SECRET_QUERY,
        params={"top_k": 5, "source": "obsidian"},
        returned_ids=[3, 7],
        chars_returned=812,
        status="success",
        duration_ms=4,
    )

    row = db.fetchone("SELECT * FROM mcp_access_log WHERE id = ?;", (entry_id,))
    assert row["tool"] == "search_docs"
    assert row["query_len"] == len(SECRET_QUERY)
    assert re.fullmatch(r"[0-9a-f]{64}", row["query_hmac"])
    assert row["query_hmac"] == log.query_hmac(SECRET_QUERY)
    assert row["returned_ids_json"] == "[3, 7]"
    assert row["chars_returned"] == 812
    db.commit()
    for path in (config.database_path, config.database_path.with_name(config.database_path.name + "-wal")):
        if path.exists():
            assert SECRET_QUERY.encode() not in path.read_bytes()
    assert "cirurgia" not in " ".join(str(v) for v in dict(row).values())


def test_hmac_is_keyed_and_stable(config, db, tmp_path):
    from personal_intelligence_engine.app.services.access_log_service import AccessLog

    first = _log(config, db).query_hmac("backup")
    again = _log(config, db).query_hmac("backup")
    other_key = AccessLog(db, tmp_path / "other" / "audit.key").query_hmac("backup")

    assert first == again
    assert first != other_key
    assert config.audit_key_path == config.pie_home / "secrets" / "audit.key"
    assert len(config.audit_key_path.read_bytes()) == 32


def test_params_must_not_carry_free_text(config, db):
    log = _log(config, db)

    with pytest.raises(ValueError, match="params"):
        log.record(tool="search_docs", query=None, params={"text": "x" * 200}, status="success")


def test_access_log_rejects_unknown_status(config, db):
    with pytest.raises(sqlite3.IntegrityError):
        _log(config, db).record(tool="get_chunk", query=None, params={}, status="maybe")


def test_audit_prune_removes_only_older_rows(config, db):
    log = _log(config, db)
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    old = log.record(tool="list_entries", query=None, params={}, status="success", now=now - timedelta(days=181))
    edge = log.record(tool="list_entries", query=None, params={}, status="success", now=now - timedelta(days=179))
    new = log.record(tool="list_entries", query=None, params={}, status="success", now=now)

    removed = log.prune(older_than_days=180, now=now)

    ids = {row["id"] for row in db.fetchall("SELECT id FROM mcp_access_log;")}
    assert removed == 1
    assert old not in ids
    assert {edge, new} <= ids
    prune_rows = db.fetchall("SELECT params_json FROM mcp_access_log WHERE tool = 'audit_prune';")
    assert len(prune_rows) == 1
    assert '"removed": 1' in prune_rows[0]["params_json"]
    with pytest.raises(ValueError):
        log.prune(older_than_days=0, now=now)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_audit_key_is_owner_only(config, db):
    _log(config, db).query_hmac("x")

    assert stat.S_IMODE(config.audit_key_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(config.audit_key_path.parent.stat().st_mode) == 0o700


def test_cli_audit_list_and_prune(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("PIE_HOME", str(home))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    runner = CliRunner()

    empty = runner.invoke(cli, ["audit", "list"])
    assert empty.exit_code == 0, empty.output
    assert "No MCP access recorded" in empty.output
    assert not (home / "pie.db").exists()

    config = Config()
    config.ensure_dirs()
    database = Database(config)
    database.run_migrations()
    log = _log(config, database)
    log.record(tool="search_docs", query=SECRET_QUERY, params={"top_k": 5}, returned_ids=[1], status="success")
    log.record(
        tool="get_chunk",
        query=None,
        params={},
        status="success",
        now=datetime.now(UTC) - timedelta(days=200),
    )
    database.close()

    listed = runner.invoke(cli, ["audit", "list", "--since", "30"])
    assert listed.exit_code == 0, listed.output
    assert "search_docs" in listed.output
    assert "get_chunk" not in listed.output
    assert SECRET_QUERY not in listed.output
    assert re.search(r"query \d+ chars", listed.output)

    refused = runner.invoke(cli, ["audit", "prune"], input="n\n")
    assert refused.exit_code != 0

    pruned = runner.invoke(cli, ["audit", "prune", "--yes"])
    assert pruned.exit_code == 0, pruned.output
    assert "Removed 1" in pruned.output
    assert "older than 180 days" in pruned.output
