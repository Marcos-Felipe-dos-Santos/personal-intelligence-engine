"""Stdio MCP servers for a client such as Claude Desktop or Claude Code, one per scope.

- `brain` (default): the document index, search_docs and get_chunk;
- `diary`: the journal, search_memory, get_entry, list_entries and report.

A process serves a single scope, so a client connected to the brain has no way
to reach the diary (ADR-0008).

stdout carries only JSON-RPC: logging goes to stderr and is configured before
anything else runs. Started directly or over SSH:
    ssh -T mac-homelab /opt/pie/bin/pie-mcp-brain
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import Field

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.mcp_server.tools import (
    DEFAULT_TOP_K,
    MAX_LIST_LIMIT,
    MAX_QUERY_CHARS,
    AuditUnavailableError,
    PIETools,
    StartupError,
    ToolInputError,
)

Query = Annotated[str, Field(min_length=1, max_length=MAX_QUERY_CHARS, description="Search words (pt-BR or English).")]
TopK = Annotated[int, Field(ge=1, le=20, description="Maximum number of results.")]

DEFAULT_SCOPE = "brain"

BRAIN_INSTRUCTIONS = (
    "PIE's second brain: notes, documents and project docs from the user's synced folders. "
    "search_docs/get_chunk return evidence spans (file, section, character offsets) that should be cited. "
    "The user's diary is a separate server and is not reachable from here. Every call is logged without the query text."
)
DIARY_INSTRUCTIONS = (
    "The user's personal diary, connected only when they want it. search_memory/get_entry/list_entries read entries; "
    "report writes a report like 'pie report'. Do not copy diary content into files or other tools unless the user "
    "asks. Every call is logged without the query text."
)


def _guard(call: Callable[[], dict]) -> dict:
    from mcp.server.mcpserver.exceptions import ToolError

    try:
        return call()
    except ToolInputError as exc:
        raise ToolError(str(exc)) from exc
    except AuditUnavailableError as exc:
        raise ToolError("PIE could not record this access, so the result was withheld; try again") from exc


def build_server(config: Config | None = None, tools: PIETools | None = None, *, scope: str = DEFAULT_SCOPE) -> Any:
    """Create the MCPServer of one scope. Raises StartupError if pie.db is not usable.

    The default is the brain: serving the diary always takes an explicit choice.
    """
    if scope not in SCOPES:
        raise ValueError(f"unknown scope {scope!r}; choose one of: {', '.join(SCOPES)}")
    from mcp.server import MCPServer

    pie = tools or PIETools.open(config)
    title, instructions, register = SCOPES[scope]
    server = MCPServer(name=f"pie-{scope}", title=title, instructions=instructions)
    register(server, pie)
    return server


def _register_diary(server: Any, pie: PIETools) -> None:
    from mcp.types import ToolAnnotations

    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @server.tool(annotations=read_only, structured_output=True)
    def search_memory(
        query: Query,
        project: str | None = None,
        entry_type: str | None = None,
        area: Annotated[str | None, Field(description="life area, such as saude or trabalho")] = None,
        top_k: TopK = DEFAULT_TOP_K,
    ) -> dict[str, Any]:
        """Search the journal (accent- and case-insensitive); returns entries with a snippet around the match.

        match is "all" when the entries have every word, "any" when only some words matched (weaker evidence).
        """
        return _guard(lambda: pie.search_memory(query, project=project, entry_type=entry_type, area=area, top_k=top_k))

    @server.tool(annotations=read_only, structured_output=True)
    def get_entry(structured_entry_id: str) -> dict[str, Any]:
        """One journal entry: structured fields, raw text (up to 4,000 chars) and its note's file name."""
        return _guard(lambda: pie.get_entry(structured_entry_id))

    @server.tool(annotations=read_only, structured_output=True)
    def list_entries(
        status: Literal["valid", "needs_review", "invalid"] | None = None,
        project: str | None = None,
        entry_type: str | None = None,
        area: Annotated[str | None, Field(description="life area, such as saude or trabalho")] = None,
        since: Annotated[str | None, Field(description="YYYY-MM-DD")] = None,
        limit: Annotated[int, Field(ge=1, le=MAX_LIST_LIMIT)] = 20,
    ) -> dict[str, Any]:
        """Latest journal entries, newest first, with optional filters."""
        return _guard(
            lambda: pie.list_entries(
                status=status, project=project, entry_type=entry_type, area=area, since=since, limit=limit
            )
        )

    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
        structured_output=True,
    )
    def report(
        kind: Literal["daily", "weekly", "project", "decisions", "tasks"],
        date: Annotated[str | None, Field(description="YYYY-MM-DD, for daily and weekly")] = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        """Generate a report like 'pie report' (writes the Markdown file and records it); returns its Markdown."""
        return _guard(lambda: pie.report(kind, date=date, project=project))


def _register_brain(server: Any, pie: PIETools) -> None:
    from mcp.types import ToolAnnotations

    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @server.tool(annotations=read_only, structured_output=True)
    def search_docs(query: Query, source: str | None = None, top_k: TopK = DEFAULT_TOP_K) -> dict[str, Any]:
        """Search indexed notes and documents; each hit has file, section, character offsets and a snippet.

        match is "all" when the hits have every word, "any" when only some words matched (weaker evidence).
        """
        return _guard(lambda: pie.search_docs(query, source=source, top_k=top_k))

    @server.tool(annotations=read_only, structured_output=True)
    def get_chunk(chunk_id: int, context: Annotated[int, Field(ge=0, le=2)] = 0) -> dict[str, Any]:
        """One indexed chunk by id, with up to two neighbouring chunks on each side."""
        return _guard(lambda: pie.get_chunk(chunk_id, context=context))


SCOPES: dict[str, tuple[str, str, Callable[[Any, PIETools], None]]] = {
    "brain": ("PIE — second brain", BRAIN_INSTRUCTIONS, _register_brain),
    "diary": ("PIE — diary", DIARY_INSTRUCTIONS, _register_diary),
}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pie-mcp", description="PIE MCP server over stdio.")
    parser.add_argument("--scope", choices=list(SCOPES), default=DEFAULT_SCOPE, help="what to serve (default: brain)")
    scope = parser.parse_args(argv).scope
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="pie-mcp %(levelname)s %(message)s")
    from personal_intelligence_engine.app.config import load_environment
    from personal_intelligence_engine.storage.filesystem import apply_private_umask

    apply_private_umask()
    load_environment()
    try:
        server = build_server(Config(), scope=scope)
    except ImportError:
        print("pie-mcp needs the 'mcp' extra: pip install 'personal-intelligence-engine[mcp]'", file=sys.stderr)
        raise SystemExit(2) from None
    except StartupError as exc:
        print(f"pie-mcp: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    server.run("stdio")
