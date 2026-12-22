"""Two MCP servers: the second brain (default) never exposes the diary."""

import asyncio
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp

_REPO_ROOT = Path(__file__).resolve().parents[1]
BRAIN_TOOLS = {"search_docs", "get_chunk"}
DIARY_TOOLS = {"search_memory", "get_entry", "list_entries", "report"}

pytestmark = pytest.mark.xfail(strict=True, reason="a single MCP server exposes the diary and the documents")


@pytest.fixture
def config(tmp_path):
    config = Config(pie_home=tmp_path / "home", extractor_backend="fake")
    app = PIEApp(config)
    app.add_entry("Decidi trocar o roteador")
    app.close()
    return config


def _tool_names(server) -> set[str]:
    from mcp import Client

    async def run():
        async with Client(server) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    return asyncio.run(run())


def test_each_scope_registers_only_its_tools(config):
    pytest.importorskip("mcp")
    from personal_intelligence_engine.mcp_server.server import build_server

    assert _tool_names(build_server(config, scope="brain")) == BRAIN_TOOLS
    assert _tool_names(build_server(config, scope="diary")) == DIARY_TOOLS


def test_the_default_scope_is_the_brain(config):
    pytest.importorskip("mcp")
    from personal_intelligence_engine.mcp_server.server import build_server

    assert _tool_names(build_server(config)) == BRAIN_TOOLS


def test_unknown_scope_is_refused(config):
    from personal_intelligence_engine.mcp_server.server import build_server

    with pytest.raises(ValueError, match="scope"):
        build_server(config, scope="everything")


def test_process_without_scope_serves_only_the_brain(config):
    pytest.importorskip("mcp")
    from mcp import StdioServerParameters

    env = {
        **os.environ,
        "PIE_HOME": str(config.pie_home),
        "PYTHON_DOTENV_DISABLED": "1",
        "PYTHONPATH": str(_REPO_ROOT),
    }
    module = ["-m", "personal_intelligence_engine.mcp_server"]

    assert _tool_names(StdioServerParameters(command=sys.executable, args=module, env=env)) == BRAIN_TOOLS
    diary = StdioServerParameters(command=sys.executable, args=[*module, "--scope", "diary"], env=env)
    assert _tool_names(diary) == DIARY_TOOLS


def test_brain_tools_never_open_the_journal_tables(config, tmp_path, monkeypatch):
    from personal_intelligence_engine.index.database import open_index_database
    from personal_intelligence_engine.index.ingest import ingest_folder
    from personal_intelligence_engine.mcp_server import tools as tools_module

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "rede.md").write_text("# Rede\n\nO roteador novo.\n", encoding="utf-8")
    db = open_index_database(config.index_database_path)
    db.run_migrations()
    ingest_folder(db, docs, source_name="notas", stability_seconds=0)
    db.close()

    opened = []
    real_connect = tools_module.connect_readonly
    monkeypatch.setattr(tools_module, "connect_readonly", lambda path: opened.append(Path(path).name) or real_connect(path))
    tools = tools_module.PIETools.open(config)

    assert tools.search_docs("roteador")["hits"]
    assert opened == [config.index_database_path.name]

    # The brain is still audited in pie.db.
    conn = sqlite3.connect(config.database_path)
    assert [row[0] for row in conn.execute("SELECT tool FROM mcp_access_log;")] == ["search_docs"]
    conn.close()


def test_deploy_has_one_wrapper_per_scope():
    bin_dir = _REPO_ROOT / "deploy" / "bin"
    for scope in ("brain", "diary"):
        text = (bin_dir / f"pie-mcp-{scope}").read_text(encoding="utf-8")
        last = text.strip().splitlines()[-1]
        assert last.startswith("exec ") and last.endswith(f"--scope {scope}"), last
        # The forced command must decide the scope, never what the client asked for.
        assert '"$@"' not in text and "SSH_ORIGINAL_COMMAND" not in text
    assert not (bin_dir / "pie-mcp-wrapper").exists()


def test_cli_serve_accepts_the_scope():
    from personal_intelligence_engine.app.cli.commands import cli

    result = CliRunner().invoke(cli, ["mcp", "serve", "--help"])

    assert result.exit_code == 0
    assert "--scope" in result.output
