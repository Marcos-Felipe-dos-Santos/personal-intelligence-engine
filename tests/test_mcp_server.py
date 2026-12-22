"""MCP server: read tools over pie.db and index.db, one access-log row per call, fail-closed audit."""

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp

_REPO_ROOT = Path(__file__).resolve().parents[1]
SECRET = "consulta pessoal sobre o roteador"


@pytest.fixture
def config(tmp_path):
    return Config(pie_home=tmp_path / "home", extractor_backend="fake")


@pytest.fixture
def populated(config, tmp_path):
    """A journal with two entries and an index with one folder."""
    app = PIEApp(config)
    first = app.add_entry("Decidi trocar o roteador por um modelo com VLAN", project="homelab")
    app.add_entry("Comprei pão e café", project="casa")
    app.close()

    from personal_intelligence_engine.index.database import open_index_database
    from personal_intelligence_engine.index.ingest import ingest_folder

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "rede.md").write_text("# Rede\n\nO roteador novo separa a VLAN de IoT.\n", encoding="utf-8")
    db = open_index_database(config.index_database_path)
    db.run_migrations()
    ingest_folder(db, vault, source_name="notas", stability_seconds=0)
    db.close()
    return first


def _tools(config):
    from personal_intelligence_engine.mcp_server.tools import PIETools

    return PIETools.open(config)


def _log_rows(config):
    conn = sqlite3.connect(config.database_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM mcp_access_log ORDER BY created_at, rowid;")]
    conn.close()
    return rows


def test_server_refuses_missing_db_without_creating_it(config):
    from personal_intelligence_engine.mcp_server.tools import StartupError

    with pytest.raises(StartupError, match="pie.db"):
        _tools(config)
    assert not config.database_path.exists()


def test_server_refuses_pending_migrations(config, populated):
    from personal_intelligence_engine.mcp_server.tools import StartupError

    conn = sqlite3.connect(config.database_path)
    conn.execute("DELETE FROM schema_migrations WHERE version = '007_create_mcp_access_log';")
    conn.commit()
    conn.close()

    with pytest.raises(StartupError, match="pending migrations"):
        _tools(config)


def test_search_memory_and_get_entry_are_logged_without_query_text(config, populated):
    tools = _tools(config)
    try:
        hits = tools.search_memory(SECRET.split()[-1])
        detail = tools.get_entry(populated["structured_entry_id"])
        listed = tools.list_entries(project="homelab")
    finally:
        tools.close()

    assert [hit["structured_entry_id"] for hit in hits["entries"]] == [populated["structured_entry_id"]]
    assert "roteador" in hits["entries"][0]["snippet"]
    assert detail["raw_content"].startswith("Decidi trocar o roteador")
    assert "/" not in detail["note_name"] and "\\" not in detail["note_name"]
    assert [e["project"] for e in listed["entries"]] == ["homelab"]

    rows = _log_rows(config)
    assert [r["tool"] for r in rows] == ["search_memory", "get_entry", "list_entries"]
    assert all(r["status"] == "success" for r in rows)
    assert rows[0]["query_len"] == len("roteador")
    assert json.loads(rows[0]["returned_ids_json"]) == [populated["structured_entry_id"]]
    assert all(r["chars_returned"] > 0 for r in rows)


def test_search_docs_and_get_chunk_return_evidence(config, populated):
    tools = _tools(config)
    try:
        found = tools.search_docs("roteador")
        chunk = tools.get_chunk(found["hits"][0]["chunk_id"])
    finally:
        tools.close()

    hit = found["hits"][0]
    assert (hit["source"], hit["rel_path"]) == ("notas", "rede.md")
    assert hit["char_end"] > hit["char_start"]
    assert "roteador" in chunk["text"]
    assert [r["tool"] for r in _log_rows(config)] == ["search_docs", "get_chunk"]


def test_invalid_input_is_an_error_and_is_logged(config, populated):
    from personal_intelligence_engine.mcp_server.tools import ToolInputError

    tools = _tools(config)
    try:
        with pytest.raises(ToolInputError):
            tools.get_entry("nao-existe")
        with pytest.raises(ToolInputError):
            tools.search_docs("   ")
        with pytest.raises(ToolInputError):
            tools.list_entries(entry_type="inventado")
        with pytest.raises(ToolInputError):
            tools.search_memory("x", top_k=21)
    finally:
        tools.close()

    rows = _log_rows(config)
    assert [r["status"] for r in rows] == ["error"] * 4
    assert rows[0]["error_code"] == "not_found"


def test_tool_fails_closed_when_audit_insert_fails(config, populated, monkeypatch):
    from personal_intelligence_engine.app.services.access_log_service import AccessLog
    from personal_intelligence_engine.mcp_server.tools import AuditUnavailableError

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(AccessLog, "record", broken)
    tools = _tools(config)
    try:
        with pytest.raises(AuditUnavailableError):
            tools.search_docs("roteador")
    finally:
        tools.close()


def test_search_docs_without_index_is_an_input_error(config, populated):
    from personal_intelligence_engine.mcp_server.tools import ToolInputError

    config.index_database_path.unlink()
    tools = _tools(config)
    try:
        with pytest.raises(ToolInputError, match="index"):
            tools.search_docs("roteador")
    finally:
        tools.close()
    assert not config.index_database_path.exists()


def test_report_tool_writes_report_and_audit(config, populated):
    tools = _tools(config)
    try:
        report = tools.report("project", project="homelab")
    finally:
        tools.close()

    assert "roteador" in report["markdown"]
    assert report["file_name"].endswith(".md") and "/" not in report["file_name"]
    assert (config.reports_dir / report["file_name"]).exists()
    conn = sqlite3.connect(config.database_path)
    assert conn.execute("SELECT COUNT(*) FROM reports;").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'report_generated';").fetchone()[0] == 1
    conn.close()
    assert [r["tool"] for r in _log_rows(config)] == ["report"]


def test_mcp_server_lists_and_calls_tools_in_memory(config, populated):
    pytest.importorskip("mcp")
    from mcp import Client

    from personal_intelligence_engine.mcp_server.server import build_server

    async def run():
        async with Client(build_server(config, scope="brain")) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            ok = await client.call_tool("search_docs", {"query": "roteador"})
        async with Client(build_server(config, scope="diary")) as client:
            names |= {tool.name for tool in (await client.list_tools()).tools}
            bad = await client.call_tool("get_entry", {"structured_entry_id": "nao-existe"})
        return names, ok, bad

    names, ok, bad = asyncio.run(run())

    assert names == {"search_memory", "get_entry", "list_entries", "report", "search_docs", "get_chunk"}
    assert not ok.is_error
    assert ok.structured_content["hits"][0]["rel_path"] == "rede.md"
    assert bad.is_error


def test_stdout_only_jsonrpc(config, populated):
    pytest.importorskip("mcp")
    from mcp import Client, StdioServerParameters

    env = {
        **os.environ,
        "PIE_HOME": str(config.pie_home),
        "PYTHON_DOTENV_DISABLED": "1",
        "PYTHONPATH": str(_REPO_ROOT),
    }
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "personal_intelligence_engine.mcp_server", "--scope", "diary"], env=env
    )

    async def run():
        async with Client(params) as client:
            tools = await client.list_tools()
            result = await client.call_tool("search_memory", {"query": "roteador"})
            return {tool.name for tool in tools.tools}, result

    names, result = asyncio.run(run())

    assert "search_memory" in names
    assert not result.is_error
