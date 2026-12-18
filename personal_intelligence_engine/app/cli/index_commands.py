"""`pie index` commands: ingest folders into the document index and show its state.

The CLI is the only place (besides the future MCP server) that knows both the
journal Config and the index package; the index itself never imports `app`.
"""

from __future__ import annotations

from pathlib import Path

import click

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.index.database import open_index_database
from personal_intelligence_engine.index.ingest import ingest_folder
from personal_intelligence_engine.index.search import DEFAULT_TOP_K, MAX_TOP_K, search_docs
from personal_intelligence_engine.index.sources.folder import DEFAULT_MAX_BYTES, DEFAULT_STABILITY_SECONDS
from personal_intelligence_engine.storage.sqlite import connect_readonly


@click.group(name="index")
def index_group() -> None:
    """Document index (notes and documents from synced folders)."""


@index_group.command(name="ingest")
@click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--source", "source_name", required=True, help="Stable name for this folder, e.g. 'obsidian'.")
@click.option(
    "--stability-seconds",
    type=click.FloatRange(min=0),
    default=DEFAULT_STABILITY_SECONDS,
    show_default=True,
    help="Skip files modified more recently than this (sync may still be writing them).",
)
@click.option(
    "--max-bytes",
    type=click.IntRange(min=1),
    default=DEFAULT_MAX_BYTES,
    show_default=True,
    help="Skip files larger than this.",
)
def index_ingest(folder: Path, source_name: str, stability_seconds: float, max_bytes: int) -> None:
    """Index Markdown and text files from FOLDER, incrementally."""
    config = Config()
    db = open_index_database(config.index_database_path)
    try:
        db.run_migrations()
        stats = ingest_folder(
            db, folder, source_name=source_name, stability_seconds=stability_seconds, max_bytes=max_bytes
        )
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        db.close()

    click.echo(f"[OK] Ingest run {stats.run_id} for source '{source_name}' ({folder.resolve()})")
    for label in ("scanned", "added", "updated", "moved", "deleted", "skipped", "deferred"):
        click.echo(f"   {label + ':':<10} {getattr(stats, label)}")
    if stats.deferred:
        click.echo("   Deferred files were modified moments ago and will be indexed on the next run.")


@index_group.command(name="stats")
def index_stats() -> None:
    """Show sources, document counts and the last ingest run."""
    config = Config()
    if not config.index_database_path.exists():
        click.echo(f"No index yet at {config.index_database_path}. Run 'pie index ingest <folder> --source <name>'.")
        return
    db = open_index_database(config.index_database_path)
    try:
        if db.pending_migrations():
            db.run_migrations()
        sources = db.fetchall("SELECT id, name, kind, root FROM sources ORDER BY name;")
        click.echo(f"Index: {config.index_database_path}")
        if not sources:
            click.echo("No sources yet.")
        for source in sources:
            counts = {
                row["status"]: row["n"]
                for row in db.fetchall(
                    "SELECT status, COUNT(*) AS n FROM documents WHERE source_id = ? GROUP BY status;", (source["id"],)
                )
            }
            chunks = db.fetchone(
                "SELECT COUNT(*) AS n FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.source_id = ?;",
                (source["id"],),
            )["n"]
            last = db.fetchone(
                "SELECT started_at, status, added, updated, moved, deleted FROM ingest_runs "
                "WHERE source_id = ? ORDER BY id DESC LIMIT 1;",
                (source["id"],),
            )
            click.echo("")
            click.echo(f"Source: {source['name']} ({source['kind']}) {source['root'] or ''}")
            click.echo(f"   active documents:    {counts.get('active', 0)}")
            click.echo(f"   duplicate documents: {counts.get('duplicate', 0)}")
            click.echo(f"   deleted documents:   {counts.get('deleted', 0)}")
            click.echo(f"   chunks:              {chunks}")
            if last is not None:
                click.echo(
                    f"   last run:            {last['started_at']} {last['status']} "
                    f"(+{last['added']} ~{last['updated']} >{last['moved']} -{last['deleted']})"
                )
    finally:
        db.close()


@index_group.command(name="search")
@click.argument("query")
@click.option("--source", "source_name", default=None, help="Only search this source.")
@click.option(
    "--top-k",
    type=click.IntRange(min=1, max=MAX_TOP_K),
    default=DEFAULT_TOP_K,
    show_default=True,
    help="Maximum number of results.",
)
def index_search(query: str, source_name: str | None, top_k: int) -> None:
    """Search indexed documents (accent- and case-insensitive) and show where each match is."""
    config = Config()
    if not config.index_database_path.exists():
        click.echo(f"No index yet at {config.index_database_path}. Run 'pie index ingest <folder> --source <name>'.")
        return
    conn = connect_readonly(config.index_database_path)
    try:
        result = search_docs(conn, query, top_k=top_k, source=source_name)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        conn.close()

    if not result.hits:
        click.echo("No documents found.")
        return
    click.echo(f"Document results ({len(result.hits)}):")
    for hit in result.hits:
        location = hit.rel_path or hit.url or "?"
        click.echo("")
        click.echo(f"{hit.source}:{location}  (chunk {hit.chunk_id}, chars {hit.char_start}-{hit.char_end})")
        if hit.title:
            click.echo(f"   title:   {hit.title}")
        if hit.heading_path:
            click.echo(f"   section: {hit.heading_path}")
        click.echo(f"   score:   {hit.score:.4g}")
        click.echo(f"   snippet: {' '.join(hit.snippet.split())}")
    if result.truncated:
        click.echo("")
        click.echo("Results were cut to keep the output short; refine the query or lower --top-k.")
