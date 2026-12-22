"""Stdio MCP server: exposes PIETools to a client such as Claude Desktop or Claude Code.

stdout carries only JSON-RPC: logging goes to stderr and is configured before
anything else runs. Started directly or over SSH:
    ssh -T mac-homelab /opt/pie/bin/pie-mcp-wrapper
"""

from __future__ import annotations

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

INSTRUCTIONS = (
    "PIE is the user's local, curated memory. search_memory/get_entry/list_entries read the reviewed journal; "
    "search_docs/get_chunk read notes and documents from synced folders, with evidence spans (file, section, "
    "character offsets) that should be cited. report writes a report like 'pie report'. Every call is logged "
    "without the query text."
)


def _guard(call: Callable[[], dict]) -> dict:
    from mcp.server.mcpserver.exceptions import ToolError

    try:
        return call()
    except ToolInputError as exc:
        raise ToolError(str(exc)) from exc
    except AuditUnavailableError as exc:
        raise ToolError("PIE could not record this access, so the result was withheld; try again") from exc


def build_server(config: Config | None = None, tools: PIETools | None = None) -> Any:
    """Create the MCPServer with the six PIE tools. Raises StartupError if pie.db is not usable."""
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    pie = tools or PIETools.open(config)
    server = MCPServer(name="pie", title="PIE — Personal Intelligence Engine", instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @server.tool(annotations=read_only, structured_output=True)
    def search_memory(
        query: Query,
        project: str | None = None,
        entry_type: str | None = None,
        top_k: TopK = DEFAULT_TOP_K,
    ) -> dict[str, Any]:
        """Search the journal (accent- and case-insensitive); returns entries with a snippet around the match.

        match is "all" when the entries have every word, "any" when only some words matched (weaker evidence).
        """
        return _guard(lambda: pie.search_memory(query, project=project, entry_type=entry_type, top_k=top_k))

    @server.tool(annotations=read_only, structured_output=True)
    def get_entry(structured_entry_id: str) -> dict[str, Any]:
        """One journal entry: structured fields, raw text (up to 4,000 chars) and its note's file name."""
        return _guard(lambda: pie.get_entry(structured_entry_id))

    @server.tool(annotations=read_only, structured_output=True)
    def list_entries(
        status: Literal["valid", "needs_review", "invalid"] | None = None,
        project: str | None = None,
        entry_type: str | None = None,
        since: Annotated[str | None, Field(description="YYYY-MM-DD")] = None,
        limit: Annotated[int, Field(ge=1, le=MAX_LIST_LIMIT)] = 20,
    ) -> dict[str, Any]:
        """Latest journal entries, newest first, with optional filters."""
        return _guard(
            lambda: pie.list_entries(status=status, project=project, entry_type=entry_type, since=since, limit=limit)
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

    return server


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="pie-mcp %(levelname)s %(message)s")
    from personal_intelligence_engine.app.config import load_environment
    from personal_intelligence_engine.storage.filesystem import apply_private_umask

    apply_private_umask()
    load_environment()
    try:
        server = build_server(Config())
    except ImportError:
        print("pie-mcp needs the 'mcp' extra: pip install 'personal-intelligence-engine[mcp]'", file=sys.stderr)
        raise SystemExit(2) from None
    except StartupError as exc:
        print(f"pie-mcp: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    server.run("stdio")
