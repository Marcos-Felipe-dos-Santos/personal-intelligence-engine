"""`pie index` commands: ingest folders into the document index and show its state.

The CLI is the only place (besides the future MCP server) that knows both the
journal Config and the index package; the index itself never imports `app`.
"""

from __future__ import annotations

import json
from pathlib import Path

import click

from personal_intelligence_engine.app.cli.output import APPROXIMATE_NOTE
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.index.database import open_index_database
from personal_intelligence_engine.index.evaluation import EvaluationReport, evaluate, evaluate_corpus, load_questions
from personal_intelligence_engine.index.health import rebuild_fts
from personal_intelligence_engine.index.ingest import ingest_folder, remove_source
from personal_intelligence_engine.index.search import DEFAULT_TOP_K, MAX_TOP_K, search_docs
from personal_intelligence_engine.index.sources.folder import DEFAULT_MAX_BYTES, DEFAULT_STABILITY_SECONDS
from personal_intelligence_engine.storage.fts import MATCH_ANY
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
    """Index Markdown, text and PDF files from FOLDER, incrementally."""
    config = Config()
    _refuse_diary_folders(config, folder)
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


def _refuse_diary_folders(config: Config, folder: Path) -> None:
    """Keep the diary out of the document index, which Claude can always read (ADR-0008)."""
    target = folder.resolve()
    for diary in (config.notes_dir, config.reports_dir, config.export_dir, config.backup_dir):
        private = diary.resolve()
        if target.is_relative_to(private) or private.is_relative_to(target):
            removed = _remove_sources_at(config, target)
            raise click.ClickException(
                f"{target} contains or belongs to the diary ({private}). "
                "The document index is always open to Claude, so the diary cannot go in it."
                + (f" It had been indexed before: {removed} documents were removed from the index." if removed else "")
            )


def _remove_sources_at(config: Config, folder: Path) -> int:
    """Take out what an older version indexed from a folder that is now refused."""
    if not config.index_database_path.exists():
        return 0
    db = open_index_database(config.index_database_path)
    try:
        db.run_migrations()
        sources = db.fetchall("SELECT id, root FROM sources WHERE root IS NOT NULL;")
        return sum(remove_source(db, row["id"]) for row in sources if Path(row["root"]) == folder)
    finally:
        db.close()


@index_group.command(name="remove")
@click.argument("source_name")
def index_remove(source_name: str) -> None:
    """Forget a source: its documents leave the index; the files stay where they are."""
    config = Config()
    if not config.index_database_path.exists():
        raise click.ClickException(f"No index yet at {config.index_database_path}.")
    db = open_index_database(config.index_database_path)
    try:
        db.run_migrations()
        source = db.fetchone("SELECT id FROM sources WHERE name = ?;", (source_name,))
        if source is None:
            raise click.ClickException(f"No source named '{source_name}'. See 'pie index stats'.")
        removed = remove_source(db, source["id"])
    finally:
        db.close()
    click.echo(f"[OK] Source '{source_name}' removed from the index ({removed} documents).")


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
    if result.match == MATCH_ANY:
        click.echo(APPROXIMATE_NOTE)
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


@index_group.command(name="rebuild-search-index")
def index_rebuild_search_index() -> None:
    """Rebuild the document full-text index from the chunks (repair only; it is kept in sync automatically)."""
    config = Config()
    if not config.index_database_path.exists():
        click.echo(f"No index yet at {config.index_database_path}.")
        return
    db = open_index_database(config.index_database_path)
    try:
        count = rebuild_fts(db)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        db.close()
    click.echo(f"[OK] Document search index rebuilt: {count} chunks indexed.")

@click.command(name="retrieval")
@click.argument("questions_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--corpus",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Index this folder into a temporary index (deleted afterwards) instead of using index.db.",
)
@click.option("--json", "as_json", is_flag=True, help="Print the full report as JSON.")
def evaluate_retrieval(questions_file: Path, corpus: Path | None, as_json: bool) -> None:
    """Measure document search (recall@5, MRR@10, latency) on QUESTIONS_FILE.

    Methods: `like` (substring baseline) and `fts` use each question's short query;
    `fts-question` searches with the whole question.
    """
    config = Config()
    try:
        questions = load_questions(questions_file)
        if corpus is not None:
            work_dir = config.index_database_path.parent
            work_dir.mkdir(parents=True, exist_ok=True)
            report = evaluate_corpus(corpus, questions, work_dir=work_dir)
        else:
            if not config.index_database_path.exists():
                raise click.ClickException(
                    f"No index yet at {config.index_database_path}. Run 'pie index ingest' or pass --corpus."
                )
            conn = connect_readonly(config.index_database_path)
            try:
                report = evaluate(conn, questions)
            finally:
                conn.close()
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    if as_json:
        click.echo(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        return
    _print_report(report, len(questions))


def _print_report(report: EvaluationReport, total: int) -> None:
    click.echo(f"Retrieval evaluation: {total} questions, recall@{report.k}, MRR@{report.mrr_k}")
    click.echo("")
    click.echo(f"{'method':<14}{'category':<12}{'n':>4}  {'recall':>7}  {'MRR':>6}")
    for method, result in report.methods.items():
        rows = [*result.by_category.items(), ("all", result.overall)]
        for category, metrics in rows:
            click.echo(f"{method:<14}{category:<12}{metrics.count:>4}  {metrics.recall:>7.2f}  {metrics.mrr:>6.2f}")
    click.echo("")
    for method, result in report.methods.items():
        click.echo(f"latency {method}: p50 {result.latency_ms_p50:.2f} ms, p95 {result.latency_ms_p95:.2f} ms")
