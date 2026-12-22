"""CLI commands for PIE — Personal Intelligence Engine.

Entry point: `pie` (configured in pyproject.toml)
"""

from __future__ import annotations

import sqlite3
import tempfile
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import click
from pydantic import ValidationError

from personal_intelligence_engine.app.adapters.categorizer import CategorizationContext
from personal_intelligence_engine.app.adapters.extractor_factory import BACKENDS, build_backend
from personal_intelligence_engine.app.cli.output import APPROXIMATE_NOTE
from personal_intelligence_engine.app.config import Config, load_environment
from personal_intelligence_engine.app.domain.types import EntryType
from personal_intelligence_engine.app.evaluation.report import (
    render_extraction_evaluation_report,
    write_extraction_evaluation_report,
)
from personal_intelligence_engine.app.evaluation.runner import evaluate_extractor
from personal_intelligence_engine.app.main import PIEApp, check_extractor_backend
from personal_intelligence_engine.app.repositories.captures_repository import CapturesRepository
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.repositories.entries_repository import EntriesRepository
from personal_intelligence_engine.app.services.areas_service import AreasService
from personal_intelligence_engine.app.services.backup_export_service import DEFAULT_KEEP_BACKUPS, prune_backups
from personal_intelligence_engine.index.database import open_index_database
from personal_intelligence_engine.index.health import IndexHealth, index_health
from personal_intelligence_engine.storage.filesystem import apply_private_umask
from personal_intelligence_engine.storage.fts import MATCH_ALL, MATCH_ANY, locate_match, snippet_window

EXTRACTION_QUALITY_FIXTURES = Path(__file__).resolve().parents[1] / "evaluation" / "fixtures" / "extraction_quality_cases.json"
# Telegram drops messages after 24 hours, so half of that is already an error.
CHANNEL_WARNING = timedelta(minutes=15)
CHANNEL_ERROR = timedelta(hours=12)
EVALUATION_CASES = {
    "quality": EXTRACTION_QUALITY_FIXTURES,
    "messages": EXTRACTION_QUALITY_FIXTURES.with_name("message_cases.json"),
}


def _format_validation_error(exc: ValidationError) -> str:
    """Return a compact validation message for CLI users."""
    first_error = exc.errors()[0]
    location = ".".join(str(part) for part in first_error["loc"])
    message = first_error["msg"]
    if location:
        return f"Invalid input ({location}): {message}"
    return f"Invalid input: {message}"


def _format_cli_error(exc: Exception) -> str:
    """Convert common application exceptions into user-facing messages."""
    if isinstance(exc, ValidationError):
        return _format_validation_error(exc)
    if isinstance(exc, OSError):
        return f"Could not access configured path: {exc}"
    return str(exc)


def _shorten(value: str, limit: int = 90) -> str:
    """Return a compact single-line preview for CLI output."""
    preview = " ".join(value.split())
    if len(preview) <= limit:
        return preview
    return f"{preview[: limit - 3]}..."


def _match_snippet(content: str, query: str, limit: int = 120, *, match: str = MATCH_ALL) -> str:
    """One-line preview of `content` centred on the first word that matches `query`."""
    preview = " ".join(content.split())
    start, end = snippet_window(preview, locate_match(preview, query, match), limit)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(preview) else ""
    return f"{prefix}{preview[start:end]}{suffix}"


def _path_display(path: Path) -> tuple[str, bool]:
    """Return absolute path text and whether the configured path was relative."""
    expanded = path.expanduser()
    return str(expanded.resolve()), not expanded.is_absolute()


def _joined(value: str | list[str] | None) -> str:
    """A field value for display: lists joined by commas, "-" when empty."""
    return (", ".join(value) if isinstance(value, list) else value) or "-"


_PRESERVED_REASONS = {
    "add_override": "add override",
    "human_edit": "human edit",
    "human_review": "human review",
    "legacy_entry": "kept from entry created before overrides were stored",
}


def _render_projection_warning(result: dict) -> None:
    if result.get("warning"):
        click.echo(f"[WARNING] {result['warning']}")


def _render_reprocess_batch_summary(batch: dict, dry_run: bool) -> None:
    """Render batch reprocess totals without exposing raw content."""
    applied = batch["applied"]
    failed = batch["failed"]
    selected_ids = batch["selected_ids"]
    processed_label = "Previewed" if dry_run else "Applied"

    click.echo("Batch Summary:")
    click.echo(f"  Total selected: {len(selected_ids)}")
    click.echo(f"  Total {processed_label.lower()}: {len(applied)}")
    click.echo(f"  Total failed:   {len(failed)}")
    stale = sum(item.get("projection_status") == "stale" for item in applied)
    if stale:
        click.echo(f"  Notes needing rebuild: {stale}")
    click.echo(f"  {processed_label} IDs:")
    if applied:
        for result in applied:
            click.echo(f"    - {result['structured_entry_id']}")
    else:
        click.echo("    - -")

    click.echo("  Failed IDs:")
    if failed:
        for failure in failed:
            click.echo(f"    - {failure['structured_entry_id']}: {_shorten(failure['error'], limit=160)}")
    else:
        click.echo("    - -")
    click.echo("")


@click.group()
@click.version_option(package_name="personal-intelligence-engine")
def cli() -> None:
    """PIE — Personal Intelligence Engine.

    A local-first engine for capturing, structuring, and
    projecting personal knowledge.
    """
    apply_private_umask()
    load_environment()


@cli.command()
@click.argument("text")
@click.option("--source", default="cli", help="Source identifier for the entry.")
@click.option("--project", default=None, help="Project name for the entry.")
@click.option(
    "--type",
    "types",
    multiple=True,
    type=click.Choice(
        [t.value for t in EntryType],
        case_sensitive=False,
    ),
    help="Entry type (e.g. decision, idea, problem); repeat for more, main one first.",
)
@click.option("--area", "areas", multiple=True, help="Life area (see 'pie areas list'); can be repeated.")
@click.option(
    "--tag",
    "tags",
    multiple=True,
    help="Tag to add (can be used multiple times).",
)
@click.option(
    "--auto-approve",
    is_flag=True,
    help="Skip needs_review status for low-confidence entries.",
)
def add(
    text: str,
    source: str,
    project: str | None,
    types: tuple[str, ...],
    areas: tuple[str, ...],
    tags: tuple[str, ...],
    auto_approve: bool,
) -> None:
    """Add a new entry to PIE.

    TEXT is the raw content to capture.

    Examples:\n
        pie add "Tive uma ideia para melhorar o pipeline"\n
        pie add "Decidi usar SQLite" --project PIE --type decision\n
        pie add "Revisar SQL" --tag estudo --tag sql
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.add_entry(
            text,
            source=source,
            project=project or None,
            types=list(types) if types else None,
            areas=list(areas) if areas else None,
            tags=list(tags) if tags else None,
            auto_approve=auto_approve,
        )

        click.echo("[OK] Entry created successfully!")
        click.echo(f"   Entry ID:      {result['entry_id']}")
        click.echo(f"   Structured ID: {result['structured_entry_id']}")
        click.echo(f"   Type:          {', '.join(result['types'])}")
        if result["areas"]:
            click.echo(f"   Area:          {', '.join(result['areas'])}")
        if result.get("project"):
            click.echo(f"   Project:       {result['project']}")
        click.echo(f"   Confidence:    {result['confidence']:.0%}")
        click.echo(f"   Validation:    {result['validation_status']}")
        click.echo(f"   Note:          {result['note_path']}")

        if result["validation_status"] == "needs_review":
            click.echo("")
            click.echo("[!] Low confidence -- this entry needs human review.")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


def _render_captures(captures: dict, channels: list[dict]) -> bool:
    """Show the capture queue and the channels; False when a channel went silent for too long."""
    if not channels and not any(captures[key] for key in ("waiting", "failed", "done")):
        return True
    click.echo("")
    click.echo("Captures:")
    click.echo(f"   Waiting to be categorized: {captures['waiting']}")
    if captures["oldest_waiting"]:
        click.echo(f"   Oldest waiting since: {captures['oldest_waiting']}")
    if captures["last_error"]:
        click.echo(f"   Last categorization error: {captures['last_error']}")
    if captures["failed"]:
        click.echo(f"[WARNING] {captures['failed']} could not be categorized; see 'pie entries failed'.")

    healthy = True
    now = datetime.now(UTC)
    for channel in channels:
        last = channel["last_ok_at"]
        silent = now - datetime.fromisoformat(last) if last else None
        if silent is not None and silent < CHANNEL_WARNING:
            click.echo(f"[OK] {channel['channel']}: last contact {last}")
            continue
        too_long = silent is None or silent >= CHANNEL_ERROR
        healthy = healthy and not too_long
        click.echo(f"{'[ERROR]' if too_long else '[WARNING]'} {channel['channel']}: last contact {last or 'never'}")
        if channel["last_error"]:
            click.echo(f"   Last error: {channel['last_error']}")
        click.echo("   Is the bot running? Messages waiting more than 24 hours are lost.")
    return healthy


@cli.command()
@click.option("--deep", is_flag=True, help="Run deep health check with a test extraction.")
def doctor(deep: bool) -> None:
    """Check the configured extractor backend and database migrations."""
    try:
        config = Config()
        result = check_extractor_backend(config, deep=deep)

        applied = []
        pending = []
        journal_fts_problem: str | None = None
        journal_fts_checked = False
        journal_fts_busy: str | None = None
        captures: dict | None = None
        channels: list[dict] = []
        if not config.database_path.exists():
            if config.migrations_dir.exists():
                pending = [f.stem for f in sorted(config.migrations_dir.glob("*.sql"))]
        else:
            db = Database(config)
            try:
                pending = db.pending_migrations()
                applied = db.applied_migrations()
                if applied and not pending:
                    captures_repo = CapturesRepository(db)
                    captures, channels = captures_repo.status(), captures_repo.channels()
                if applied:
                    try:
                        journal_fts_problem = EntriesRepository(db).search_index_problem()
                        journal_fts_checked = True
                    except sqlite3.OperationalError as exc:
                        journal_fts_busy = str(exc)
            finally:
                db.close()

        index_report = None
        if config.index_database_path.exists():
            index_db = open_index_database(config.index_database_path)
            try:
                index_report = index_health(index_db)
            finally:
                index_db.close()
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc

    status = "[OK]" if result["ok"] else "[ERROR]"
    click.echo(f"{status} Extractor backend: {result['backend']}")
    click.echo(f"   Message:       {result['message']}")
    if result.get("model_name"):
        click.echo(f"   Model:         {result['model_name']}")
    if result.get("prompt_version"):
        click.echo(f"   Prompt:        {result['prompt_version']}")

    if result.get("warnings"):
        click.echo("   Warnings:")
        for warning in result["warnings"]:
            click.echo(f"     - {warning}")

    configured_paths = {
        "Database": (config.database_path, "PIE_DATABASE_PATH"),
        "Notes": (config.notes_dir, "PIE_NOTES_DIR"),
        "Reports": (config.reports_dir, "PIE_REPORTS_DIR"),
        "Backups": (config.backup_dir, "PIE_BACKUP_DIR"),
        "Exports": (config.export_dir, "PIE_EXPORT_DIR"),
        "Index": (config.index_database_path, "PIE_INDEX_DATABASE_PATH"),
    }
    relative_paths = []

    click.echo("")
    pie_home_display = str(config.pie_home) if config.pie_home else "not set — paths resolve from current directory"
    click.echo(f"PIE_HOME: {pie_home_display}")
    click.echo("Configured Paths:")
    for label, (path, env_var) in configured_paths.items():
        absolute_path, _ = _path_display(path)
        is_relative = env_var in config.cwd_relative_settings
        marker = " [relative]" if is_relative else ""
        click.echo(f"   {label}: {absolute_path}{marker}")
        if is_relative:
            relative_paths.append(label)

    if relative_paths:
        click.echo("")
        click.echo(
            "[WARNING] Relative path detected. Running PIE from a different "
            "working directory may create/use a different database."
        )
        click.echo(f"   Relative settings: {', '.join(relative_paths)}")

    click.echo("")
    click.echo("Schema Migrations:")
    if applied:
        click.echo(f"   Current Schema Version: {applied[-1][0]}")
        click.echo(f"   Applied migrations ({len(applied)}):")
        for version, applied_at in applied:
            click.echo(f"     - {version} (applied at {applied_at})")
    else:
        click.echo("   Current Schema Version: -")
        click.echo("   Applied migrations: none")

    if pending:
        click.echo(f"   Pending migrations ({len(pending)}):")
        for version in pending:
            click.echo(f"     - {version}")
    else:
        click.echo("   Pending migrations: none")

    healthy = result["ok"]
    if journal_fts_checked:
        if journal_fts_problem is None:
            click.echo("[OK] Journal search index matches the entries.")
        else:
            healthy = False
            click.echo(f"[ERROR] Journal search index: {journal_fts_problem}")
            click.echo("   Repair it with: pie entries rebuild-search-index")
    elif journal_fts_busy:
        click.echo(f"[WARNING] Journal search index not checked: {journal_fts_busy} (try again later)")
    if captures is not None and not _render_captures(captures, channels):
        healthy = False

    click.echo("")
    click.echo("Document Index:")
    if index_report is None:
        click.echo("   not created yet (run 'pie index ingest <folder> --source <name>')")
    else:
        healthy = _echo_index_health(index_report) and healthy

    if not healthy:
        raise click.exceptions.Exit(1)


def _echo_index_health(report: IndexHealth) -> bool:
    """Print the document index section of `pie doctor`; return False if the search index is broken."""
    click.echo(f"   Index migrations:  {report.applied_migrations} applied, {report.pending_migrations} pending")
    if not report.applied_migrations:
        return True
    statuses = report.documents_by_status
    click.echo(f"   Sources:           {report.sources}")
    click.echo(f"   Active documents:  {statuses.get('active', 0)}")
    others = ", ".join(f"{status} {count}" for status, count in sorted(statuses.items()) if status != "active")
    if others:
        click.echo(f"   Other documents:   {others}")
    click.echo(f"   Chunks:            {report.chunks}")
    if report.last_run is None:
        click.echo("   Last ingest:       none")
    else:
        run = report.last_run
        click.echo(f"   Last ingest:       {run['started_at']} {run['source'] or '-'} {run['status']}")
        if run.get("error"):
            click.echo(f"   Last error:        {run['error']}")
    if report.fts_busy:
        click.echo(f"[WARNING] Document search index not checked: {report.fts_busy} (an ingest may be running)")
        return True
    if report.fts_ok:
        click.echo("[OK] Document search index matches the chunks.")
        return True
    click.echo(f"[ERROR] Document search index: {report.fts_error}")
    click.echo("   Repair it with: pie index rebuild-search-index")
    return False


@cli.group()
def evaluate() -> None:
    """Run local synthetic evaluations."""


@evaluate.command(name="extraction")
@click.option(
    "--backend",
    default="fake",
    show_default=True,
    type=click.Choice(BACKENDS, case_sensitive=False),
    help="Extractor backend to evaluate.",
)
@click.option(
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Optional Markdown output path.",
)
@click.option(
    "--cases",
    type=click.Choice(["quality", "messages"]),
    default="quality",
    show_default=True,
    help="quality: the original cases; messages: chat-style messages with several types and areas.",
)
@click.option("--workers", type=click.IntRange(1, 4), default=1, show_default=True, help="Cases answered in parallel.")
@click.option("--min-score", type=click.FloatRange(min=0, max=1), default=None,
              help="Fail if the synthetic average score is below this explicit threshold.")
def evaluate_extraction(
    backend: str, output: Path | None, cases: str, workers: int, min_score: float | None
) -> None:
    """Run extraction quality evaluation and render Markdown."""
    try:
        extractor = _build_evaluation_extractor(backend)
        run = evaluate_extractor(
            extractor,
            EVALUATION_CASES[cases],
            backend=backend.strip().lower(),
            workers=workers,
        )

        if output is not None:
            saved_path = write_extraction_evaluation_report(run, output)
            click.echo(f"[OK] Extraction evaluation report saved: {saved_path}")
        else:
            click.echo(render_extraction_evaluation_report(run))
        if min_score is not None and run.average_score < min_score:
            raise click.ClickException(
                f"Extraction quality below threshold: {run.average_score:.2%} < {min_score:.2%}."
            )
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc


def _build_evaluation_extractor(backend: str):
    """Build an extractor for synthetic evaluation without opening the user's database."""
    return build_backend(backend.strip().lower(), Config(), _evaluation_context)


@lru_cache(maxsize=1)
def _evaluation_context() -> CategorizationContext:
    """The default areas, from a throwaway database, and the projects the message cases mention."""
    with tempfile.TemporaryDirectory(prefix="pie-eval-") as folder:
        # Explicit, or an absolute PIE_DATABASE_PATH would open the real diary.
        db = Database(Config(pie_home=folder, database_path=Path(folder) / "eval.db"))
        try:
            db.run_migrations()
            areas = AreasService(db).list()
        finally:
            db.close()
    return CategorizationContext(areas=areas, projects=["Horta", "Site da feira"])


@cli.group()
def review() -> None:
    """Inspect entries waiting for human review."""


@review.command(name="list")
def review_list() -> None:
    """List entries marked as needs_review."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        entries = app.list_review_entries()
        if not entries:
            click.echo("[OK] No entries need review.")
            return

        click.echo("Entries needing review:")
        for entry in entries:
            click.echo("")
            click.echo(f"Structured Entry ID: {entry['structured_entry_id']}")
            click.echo(f"Raw Entry ID:        {entry['raw_entry_id']}")
            click.echo(f"Type:                {_joined(entry['types'])}")
            click.echo(f"Area:                {_joined(entry['areas'])}")
            click.echo(f"Project:             {entry['project'] or '-'}")
            click.echo(f"Confidence:          {entry['confidence']:.0%}")
            click.echo(f"Created At:          {entry['created_at']}")
            click.echo(f"Summary:             {_shorten(entry['summary'])}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@review.command(name="show")
@click.argument("structured_entry_id")
def review_show(structured_entry_id: str) -> None:
    """Show details for one entry marked as needs_review."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        entry = app.get_review_entry(structured_entry_id)

        click.echo(f"Structured Entry ID: {entry['structured_entry_id']}")
        click.echo(f"Raw Entry ID:        {entry['raw_entry_id']}")
        click.echo(f"Type:                {_joined(entry['types'])}")
        click.echo(f"Area:                {_joined(entry['areas'])}")
        click.echo(f"Project:             {entry['project'] or '-'}")
        click.echo(f"Summary:             {entry['summary']}")
        click.echo(f"Confidence:          {entry['confidence']:.0%}")
        click.echo(f"Tags:                {', '.join(entry['tags']) if entry['tags'] else '-'}")
        click.echo(f"Validation Status:   {entry['validation_status']}")
        click.echo(f"Created At:          {entry['created_at']}")
        click.echo(f"Raw Content:         {_shorten(entry['raw_content'], limit=500)}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@review.command(name="history")
@click.argument("structured_entry_id")
def review_history(structured_entry_id: str) -> None:
    """Show audit history for one structured entry."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        history = app.get_review_history(structured_entry_id)

        click.echo(f"Structured Entry ID: {history['structured_entry_id']}")
        click.echo(f"Raw Entry ID:        {history['raw_entry_id']}")
        events = history["events"]
        if not events:
            click.echo("[OK] No audit history found for this entry.")
            return

        click.echo("Audit History:")
        for event in events:
            click.echo("")
            click.echo(f"Created At:     {event['created_at']}")
            click.echo(f"Action:         {event['action']}")
            click.echo(f"Status:         {event['status']}")
            click.echo(f"Actor:          {event['actor']}")
            click.echo(f"Method:         {event['method'] or '-'}")
            if event["model_name"]:
                click.echo(f"Model:          {event['model_name']}")
            if event["prompt_version"]:
                click.echo(f"Prompt Version: {event['prompt_version']}")
            if event["error_message"]:
                click.echo(f"Error:          {_shorten(event['error_message'], limit=160)}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@review.command(name="approve")
@click.argument("structured_entry_id")
def review_approve(structured_entry_id: str) -> None:
    """Approve one entry marked as needs_review."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.approve_review_entry(structured_entry_id)

        if result["status"] == "already_processed":
            click.echo(f"[OK] {result['message']}")
        else:
            click.echo("[OK] Review entry approved.")
            click.echo(f"   Structured Entry ID: {result['structured_entry_id']}")
            click.echo(f"   Raw Entry ID:        {result['raw_entry_id']}")
            click.echo("   Status:              processed")
            click.echo("   Validation:          valid")
        _render_projection_warning(result)
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@review.command(name="edit")
@click.argument("structured_entry_id")
@click.option("--summary", default=None, help="New summary text.")
@click.option("--project", default=None, help="New project name.")
@click.option(
    "--entry-type",
    "--type",
    "types",
    multiple=True,
    type=click.Choice([t.value for t in EntryType], case_sensitive=False),
    help="New entry type; repeat for more, main one first. Replaces the current ones.",
)
@click.option("--area", "areas", multiple=True, help="New life area; can be repeated. Replaces the current ones.")
@click.option("--tag", "tags", multiple=True, help="New tag; can be repeated. Replaces the current ones.")
@click.option("--clear-areas", is_flag=True, help="Remove every area.")
@click.option("--clear-tags", is_flag=True, help="Remove every tag.")
def review_edit(
    structured_entry_id: str,
    summary: str | None,
    project: str | None,
    types: tuple[str, ...],
    areas: tuple[str, ...],
    tags: tuple[str, ...],
    clear_areas: bool,
    clear_tags: bool,
) -> None:
    """Edit structured fields of an entry, preserving raw content.

    At least one field must be provided.

    Examples:\n
        pie review edit <id> --summary "Revised summary"\n
        pie review edit <id> --project PIE --entry-type decision\n
        pie review edit <id> --type decision --type candidate_task --area casa
    """
    if (areas and clear_areas) or (tags and clear_tags):
        raise click.UsageError("Use either new values or --clear-areas/--clear-tags, not both.")
    if summary is None and project is None and not (types or areas or tags or clear_areas or clear_tags):
        raise click.UsageError(
            "Specify at least one field to edit: --summary, --project, --entry-type, --area, --tag."
        )

    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.edit_review_entry(
            structured_entry_id,
            summary=summary,
            project=project,
            types=list(types) or None,
            areas=[] if clear_areas else list(areas) or None,
            tags=[] if clear_tags else list(tags) or None,
        )

        click.echo(f"[OK] {result['message']}")
        click.echo(f"   Structured Entry ID: {result['structured_entry_id']}")
        click.echo(f"   Raw Entry ID:        {result['raw_entry_id']}")

        _render_projection_warning(result)
        if result["changed_fields"]:
            click.echo(f"   Changed fields:      {', '.join(result['changed_fields'])}")
            before = result["before"]
            after = result["after"]
            shown_types = "types" if "types" in result["changed_fields"] else "entry_type"
            for field in ["summary", "project", shown_types, "areas", "tags"]:
                if before[field] != after[field]:
                    click.echo("")
                    click.echo(f"   {field.replace('_', ' ').title()}:")
                    click.echo(f"     Before: {_joined(before[field])}")
                    click.echo(f"     After:  {_joined(after[field])}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@review.command(name="reject")
@click.argument("structured_entry_id")
def review_reject(structured_entry_id: str) -> None:
    """Reject one entry marked as needs_review."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.reject_review_entry(structured_entry_id)

        if result["status"] == "already_processed":
            click.echo(f"[OK] {result['message']}")
        else:
            click.echo("[OK] Review entry rejected.")
            click.echo(f"   Structured Entry ID: {result['structured_entry_id']}")
            click.echo(f"   Raw Entry ID:        {result['raw_entry_id']}")
            click.echo("   Status:              processed")
            click.echo("   Validation:          invalid")
        _render_projection_warning(result)
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@cli.group()
def report() -> None:
    """Generate reports from PIE entries."""


@report.command()
@click.option(
    "--date",
    required=True,
    help="Date for the report in YYYY-MM-DD format.",
)
def daily(date: str) -> None:
    """Generate a daily report.

    Example:
        pie report daily --date 2026-05-09
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.generate_daily_report(date)

        click.echo("[OK] Daily report generated!")
        click.echo(f"   Report ID:    {result['report_id']}")
        click.echo(f"   Date:         {result['date']}")
        click.echo(f"   Entries:      {result['entry_count']}")
        click.echo(f"   File:         {result['file_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@report.command(name="weekly")
@click.option(
    "--date",
    required=True,
    help="Date for the report in YYYY-MM-DD format (any day of the week).",
)
def weekly(date: str) -> None:
    """Generate a weekly report.

    Example:
        pie report weekly --date 2026-05-09
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.generate_weekly_report(date)

        click.echo("[OK] Weekly report generated!")
        click.echo(f"   Report ID:    {result['report_id']}")
        click.echo(f"   Start Date:   {result['date_start']}")
        click.echo(f"   End Date:     {result['date_end']}")
        click.echo(f"   Entries:      {result['entry_count']}")
        click.echo(f"   File:         {result['file_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@report.command(name="project")
@click.option(
    "--project",
    required=True,
    help="Project name for the report.",
)
def project_report(project: str) -> None:
    """Generate a project report.

    Example:
        pie report project --project PIE
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.generate_project_report(project)

        click.echo("[OK] Project report generated!")
        click.echo(f"   Report ID:    {result['report_id']}")
        click.echo(f"   Project:      {result['project']}")
        click.echo(f"   Entries:      {result['entry_count']}")
        click.echo(f"   File:         {result['file_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@report.command(name="decisions")
@click.option("--project", default=None, help="Filter by project.")
@click.option("--since", default=None, help="Filter by date (YYYY-MM-DD).")
def report_decisions(project: str | None, since: str | None) -> None:
    """Generate a decisions report.

    Example:
        pie report decisions
        pie report decisions --project PIE --since 2026-01-01
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.generate_decisions_report(project=project, since=since)

        click.echo("[OK] Decisions report generated!")
        click.echo(f"   Report ID:    {result['report_id']}")
        click.echo(f"   Entries:      {result['entry_count']}")
        click.echo(f"   File:         {result['file_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@report.command(name="tasks")
@click.option("--project", default=None, help="Filter by project.")
def report_tasks(project: str | None) -> None:
    """Generate a pending tasks report.

    Example:
        pie report tasks
        pie report tasks --project PIE
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.generate_tasks_report(project=project)

        click.echo("[OK] Tasks report generated!")
        click.echo(f"   Report ID:    {result['report_id']}")
        click.echo(f"   Entries:      {result['entry_count']}")
        click.echo(f"   File:         {result['file_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@cli.group()
def entries() -> None:
    """Inspect stored entries."""


@entries.command(name="list")
@click.option("--type", "entry_type", default=None, help="Filter by entry type.")
@click.option("--project", default=None, help="Filter by project.")
@click.option("--area", default=None, help="Filter by life area (see 'pie areas list').")
@click.option("--status", "validation_status", default=None, help="Filter by validation status.")
@click.option("--limit", default=50, show_default=True, type=int, help="Maximum entries to show.")
def entries_list(
    entry_type: str | None,
    project: str | None,
    area: str | None,
    validation_status: str | None,
    limit: int,
) -> None:
    """List structured entries with optional filters.

    Examples:
        pie entries list
        pie entries list --type decision
        pie entries list --project PIE --limit 10
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        results = app.list_entries(
            entry_type=entry_type,
            project=project,
            area=area,
            validation_status=validation_status,
            limit=limit,
        )
        if not results:
            click.echo("No entries found.")
            return

        click.echo(f"Entries ({len(results)}):")
        for entry in results:
            click.echo("")
            click.echo(f"Structured Entry ID: {entry['structured_entry_id']}")
            click.echo(f"Raw Entry ID:        {entry['raw_entry_id']}")
            click.echo(f"Type:                {_joined(entry['types'])}")
            click.echo(f"Area:                {_joined(entry['areas'])}")
            click.echo(f"Project:             {entry['project'] or '-'}")
            click.echo(f"Confidence:          {entry['confidence']:.0%}")
            click.echo(f"Validation:          {entry['validation_status']}")
            click.echo(f"Created At:          {entry['created_at']}")
            click.echo(f"Summary:             {_shorten(entry['summary'])}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="show")
@click.argument("structured_entry_id")
def entries_show(structured_entry_id: str) -> None:
    """Show details for one structured entry.

    Example:
        pie entries show a1b2c3d4-e5f6-...
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        entry = app.get_entry_detail(structured_entry_id)

        click.echo(f"Structured Entry ID: {entry['structured_entry_id']}")
        click.echo(f"Raw Entry ID:        {entry['raw_entry_id']}")
        click.echo(f"Type:                {_joined(entry['types'])}")
        click.echo(f"Area:                {_joined(entry['areas'])}")
        click.echo(f"Project:             {entry['project'] or '-'}")
        click.echo(f"Summary:             {entry['summary']}")
        click.echo(f"Confidence:          {entry['confidence']:.0%}")
        click.echo(f"Tags:                {', '.join(entry['tags']) if entry['tags'] else '-'}")
        click.echo(f"Validation Status:   {entry['validation_status']}")
        click.echo(f"Created At:          {entry['created_at']}")
        click.echo(f"Updated At:          {entry['updated_at']}")
        click.echo(f"Raw Content:         {_shorten(entry['raw_content'], limit=500)}")

        # Show a compact view of structured_json
        try:
            import json

            payload = json.loads(entry.get("structured_json") or "{}")
            formatted = json.dumps(payload, indent=2, ensure_ascii=False)
            click.echo(f"Structured JSON:     {_shorten(formatted, limit=500)}")
        except (json.JSONDecodeError, TypeError):
            click.echo("Structured JSON:     -")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="reprocess")
@click.argument("structured_entry_id", required=False)
@click.option("--status", default=None, help="Filter entries to reprocess by status/validation status.")
@click.option(
    "--limit",
    default=20,
    show_default=True,
    type=click.IntRange(min=1),
    help="Maximum entries to reprocess when status is specified.",
)
@click.option("--dry-run", is_flag=True, help="Show comparison of changes without applying them.")
def entries_reprocess(
    structured_entry_id: str | None,
    status: str | None,
    limit: int,
    dry_run: bool,
) -> None:
    """Reprocess existing stored entries.

    Must specify either a structured_entry_id or --status (but not both).

    Examples:
        pie entries reprocess a1b2c3d4-e5f6-7890-abcd-ef1234567890 --dry-run
        pie entries reprocess --status needs_review
    """
    if structured_entry_id is None and status is None:
        raise click.UsageError("Must specify either STRUCTURED_ENTRY_ID or --status.")
    if structured_entry_id is not None and status is not None:
        raise click.UsageError("Cannot specify both STRUCTURED_ENTRY_ID and --status.")

    # Recommend backup before applying changes
    if not dry_run:
        click.echo(
            "[INFO] Recomenda-se realizar um backup do banco de dados (ex: 'pie backup create') antes de aplicar o reprocessamento."
        )
        click.echo("")

    app: PIEApp | None = None
    try:
        app = PIEApp()
        if structured_entry_id is not None:
            # Reprocess single entry
            result = app.reprocess_entry(structured_entry_id, dry_run=dry_run)
            results = [result]
            batch = None
        else:
            # Reprocess by status
            batch = app.reprocess_entries_by_status(status, limit=limit, dry_run=dry_run)
            results = batch["applied"]
            if not results:
                if not batch["failed"]:
                    click.echo(f"Nenhuma entrada encontrada com o status '{status}'.")
                    return
                _render_reprocess_batch_summary(batch, dry_run)
                raise click.ClickException("All selected entries failed during reprocessing.")

        # Show comparison/summary of results
        for res in results:
            entry_id = res["structured_entry_id"]
            comp = res["comparison"]
            has_changes = res["has_changes"]
            mode_str = " (Dry Run)" if dry_run else ""

            click.echo(f"Structured Entry ID: {entry_id}{mode_str}")
            _render_projection_warning(res)
            preserved = res.get("preserved") or {}
            if preserved:
                details = ", ".join(
                    f"{field} ({_PRESERVED_REASONS.get(reason, reason)})" for field, reason in preserved.items()
                )
                click.echo(f"  Preserved: {details}")
            if not has_changes:
                click.echo("  No changes detected.")
                click.echo("")
                continue

            for field, val in comp.items():
                before = val["before"]
                after = val["after"]
                if before != after:
                    before_str = f"'{before}'" if before is not None else "-"
                    after_str = f"'{after}'" if after is not None else "-"
                    if field == "confidence":
                        before_str = f"{before:.0%}"
                        after_str = f"{after:.0%}"
                    elif isinstance(after, list):
                        before_str, after_str = _joined(before), _joined(after)

                    click.echo(f"  - {field.replace('_', ' ').title()}: {before_str} -> {after_str}")
            click.echo("")

        if batch is not None:
            _render_reprocess_batch_summary(batch, dry_run)

        if not dry_run:
            if batch is not None and batch["failed"]:
                click.echo("[WARNING] Reprocessamento concluido com falhas parciais.")
            else:
                if any(res.get("projection_status") == "stale" for res in results):
                    click.echo("[WARNING] Banco atualizado; ha notas Markdown pendentes de reconstrucao.")
                else:
                    click.echo("[OK] Reprocessamento aplicado com sucesso!")

    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="failed")
@click.option("--limit", default=50, type=click.IntRange(min=1), show_default=True)
def entries_failed(limit: int) -> None:
    """List pending/error raw entries that can be retried (IDs only)."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        rows = app.entries_repo.list_retry_candidates(limit)
        for row in rows:
            click.echo(f"{row['id']}  {row['status']}  {row['created_at']}")
        if not rows:
            click.echo("No recoverable raw entries.")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="retry")
@click.argument("raw_entry_id")
def entries_retry(raw_entry_id: str) -> None:
    """Retry extraction of a preserved raw entry without duplicating it."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.retry_raw_entry(raw_entry_id)
        click.echo(f"[OK] Raw entry recovered: {result['entry_id']}")
        click.echo(f"   Structured ID: {result['structured_entry_id']}")
        click.echo(f"   Validation:    {result['validation_status']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="rebuild-note")
@click.argument("structured_entry_id")
def entries_rebuild_note(structured_entry_id: str) -> None:
    """Rebuild a Markdown note from the database without changing its contents."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.rebuild_note(structured_entry_id)
        if result["projection_status"] == "stale":
            raise click.ClickException(result["warning"])
        click.echo(f"[OK] Markdown note rebuilt: {result['note_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="rebuild-search-index")
def entries_rebuild_search_index() -> None:
    """Rebuild the full-text search index from the database (repair only; it is kept in sync automatically)."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        count = app.rebuild_search_index()
        click.echo(f"[OK] Search index rebuilt: {count} entries indexed.")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="delete")
@click.argument("structured_entry_id")
@click.option("--yes", "-y", "force", is_flag=True, help="Skip confirmation prompt.")
def entries_delete(structured_entry_id: str, force: bool) -> None:
    """Soft-delete an entry by its structured entry ID."""
    if not force:
        click.confirm(
            f"Are you sure you want to delete entry '{structured_entry_id}'? "
            "(This can be undone with 'pie entries restore')",
            abort=True,
        )

    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.delete_entry(structured_entry_id)
        click.echo(f"[OK] {result['message']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="restore")
@click.argument("structured_entry_id")
def entries_restore(structured_entry_id: str) -> None:
    """Restore a soft-deleted entry by its structured entry ID."""
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.restore_entry(structured_entry_id)
        click.echo(f"[OK] {result['message']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@entries.command(name="purge")
@click.option(
    "--older-than",
    "days_old",
    default=30,
    show_default=True,
    type=click.IntRange(min=0),
    help="Permanently delete entries soft-deleted older than N days.",
)
@click.option("--yes", "-y", "force", is_flag=True, help="Skip confirmation prompt.")
def entries_purge(days_old: int, force: bool) -> None:
    """Permanently delete soft-deleted entries."""
    if not force:
        click.confirm(
            f"Are you sure you want to permanently delete (purge) all entries soft-deleted "
            f"more than {days_old} days ago? (This action CANNOT be undone)",
            abort=True,
        )

    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.purge_deleted(days_old=days_old)
        click.echo(f"[OK] {result['message']}")
        failures = result.get("unlink_failures", [])
        if failures:
            click.echo(
                f"[!] {len(failures)} file(s) could not be removed from disk and must be deleted manually: "
                + ", ".join(failures)
            )
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@cli.command()
@click.argument("query")
@click.option("--type", "entry_type", default=None, help="Filter by entry type.")
@click.option("--project", default=None, help="Filter by project.")
@click.option("--area", default=None, help="Filter by life area (see 'pie areas list').")
@click.option("--status", "validation_status", default=None, help="Filter by validation status.")
@click.option("--limit", default=50, show_default=True, type=int, help="Maximum results to show.")
def search(
    query: str,
    entry_type: str | None,
    project: str | None,
    area: str | None,
    validation_status: str | None,
    limit: int,
) -> None:
    """Search entries by text.

    Searches across raw content, summary, project, and tags.

    Examples:
        pie search "SQLite"
        pie search "SQLite" --type decision
        pie search "pipeline" --project PIE
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        results = app.search_entries(
            query,
            entry_type=entry_type,
            project=project,
            area=area,
            validation_status=validation_status,
            limit=limit,
        )
        if not results:
            click.echo("No search results found.")
            return

        click.echo(f"Search results ({len(results)}):")
        if results[0]["match"] == MATCH_ANY:
            click.echo(APPROXIMATE_NOTE)
        for entry in results:
            click.echo("")
            click.echo(f"Structured Entry ID: {entry['structured_entry_id']}")
            click.echo(f"Raw Entry ID:        {entry['raw_entry_id']}")
            click.echo(f"Type:                {_joined(entry['types'])}")
            click.echo(f"Area:                {_joined(entry['areas'])}")
            click.echo(f"Project:             {entry['project'] or '-'}")
            click.echo(f"Confidence:          {entry['confidence']:.0%}")
            click.echo(f"Validation:          {entry['validation_status']}")
            click.echo(f"Match Source:        {entry['match_source']}")
            click.echo(f"Summary:             {_shorten(entry['summary'])}")
            click.echo(f"Snippet:             {_match_snippet(entry['raw_content'], query, match=entry['match'])}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@cli.group()
def backup() -> None:
    """Manage local database backups."""


@backup.command(name="create")
@click.option(
    "--keep",
    type=click.IntRange(min=1),
    default=None,
    help="After the backup, delete all but the newest N backups.",
)
def backup_create(keep: int | None) -> None:
    """Create a secure copy of the local SQLite database.

    Example:
        pie backup create
        pie backup create --keep 14
    """
    config = Config()
    if not config.database_path.exists():
        raise click.ClickException(
            f"Could not access configured path: Database file '{config.database_path}' does not exist."
        )

    app: PIEApp | None = None
    try:
        app = PIEApp(config=config)
        result = app.create_backup()
        click.echo(f"Backup created: {result['backup_path']}")
        if keep is not None:
            removed = app.prune_backups(keep)
            click.echo(f"Removed {len(removed)} old backups (keeping the newest {keep}).")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@backup.command(name="prune")
@click.option(
    "--keep",
    type=click.IntRange(min=1),
    default=DEFAULT_KEEP_BACKUPS,
    show_default=True,
    help="Number of newest backups to keep.",
)
@click.option("--yes", "-y", "force", is_flag=True, help="Skip the confirmation prompt.")
def backup_prune(keep: int, force: bool) -> None:
    """Delete old database backups, keeping the newest ones.

    Only files named pie-backup-YYYY-MM-DDTHHMMSS.sqlite3 in the backup folder are touched.
    """
    config = Config()
    if not force:
        click.confirm(f"Delete all but the newest {keep} backups in {config.backup_dir}?", abort=True)
    try:
        removed = prune_backups(config.backup_dir, keep)
    except (ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    click.echo(f"Removed {len(removed)} old backups (keeping the newest {keep}).")


@cli.group()
def export() -> None:
    """Export PIE Core data to portable formats."""


@export.command(name="json")
def export_json() -> None:
    """Export core tables to a single JSON file.

    Example:
        pie export json
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.export_json()
        click.echo(f"JSON export created: {result['export_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


@export.command(name="markdown")
def export_markdown() -> None:
    """Export structured entries grouped by type to Markdown.

    Example:
        pie export markdown
    """
    app: PIEApp | None = None
    try:
        app = PIEApp()
        result = app.export_markdown()
        click.echo(f"Markdown export created: {result['export_path']}")
    except (ValidationError, ValueError, OSError) as exc:
        raise click.ClickException(_format_cli_error(exc)) from exc
    finally:
        if app is not None:
            app.close()


# Command groups that live in their own modules (imported here so `cli` knows them).
from personal_intelligence_engine.app.cli.areas_commands import areas_group  # noqa: E402
from personal_intelligence_engine.app.cli.audit_commands import audit_group  # noqa: E402
from personal_intelligence_engine.app.cli.bot_commands import bot_group  # noqa: E402
from personal_intelligence_engine.app.cli.index_commands import evaluate_retrieval, index_group  # noqa: E402
from personal_intelligence_engine.app.cli.queue_commands import queue_group  # noqa: E402

cli.add_command(index_group)
cli.add_command(audit_group)
cli.add_command(areas_group)
cli.add_command(queue_group)
cli.add_command(bot_group)


@cli.group(name="mcp")
def mcp_group() -> None:
    """MCP server for Claude Desktop / Claude Code (needs the 'mcp' extra)."""


@mcp_group.command(name="serve")
@click.option(
    "--scope",
    type=click.Choice(["brain", "diary"]),
    default="brain",
    show_default=True,
    help="brain: indexed documents; diary: journal entries and reports.",
)
def mcp_serve(scope: str) -> None:
    """Run the stdio MCP server (same as 'pie-mcp'); stdout is reserved for the protocol."""
    from personal_intelligence_engine.mcp_server.server import main as serve

    serve(["--scope", scope])
evaluate.add_command(evaluate_retrieval)


if __name__ == "__main__":
    cli()
