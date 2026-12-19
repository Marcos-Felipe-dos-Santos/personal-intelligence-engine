"""`pie audit` commands: inspect and prune the MCP access log."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import click

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.services.access_log_service import DEFAULT_RETENTION_DAYS, AccessLog


def _open(config: Config) -> Database | None:
    if not config.database_path.exists():
        return None
    db = Database(config)
    if db.pending_migrations():
        db.close()
        raise click.ClickException("The database has pending migrations. Run any 'pie' write command first.")
    return db


@click.group(name="audit")
def audit_group() -> None:
    """MCP access log (what the Claude client read, without the query text)."""


@audit_group.command(name="list")
@click.option("--since", "since_days", type=click.IntRange(min=1), default=None, help="Only the last N days.")
@click.option("--limit", type=click.IntRange(min=1, max=10_000), default=100, show_default=True)
def audit_list(since_days: int | None, limit: int) -> None:
    """List recorded MCP tool calls, newest first."""
    config = Config()
    db = _open(config)
    if db is None:
        click.echo("No MCP access recorded (no database yet).")
        return
    try:
        since = datetime.now(UTC) - timedelta(days=since_days) if since_days else None
        rows = AccessLog(db, config.audit_key_path).entries(since=since, limit=limit)
    finally:
        db.close()
    if not rows:
        click.echo("No MCP access recorded.")
        return
    for row in rows:
        ids = json.loads(row["returned_ids_json"])
        query = f"query {row['query_len']} chars #{row['query_hmac'][:8]}" if row["query_hmac"] else "no query"
        status = row["status"] if not row["error_code"] else f"{row['status']} ({row['error_code']})"
        click.echo(
            f"{row['created_at']}  {row['tool']:<14} {status:<8} {query}  params {row['params_json']}  "
            f"returned {len(ids)} ids, {row['chars_returned']} chars"
        )


@audit_group.command(name="prune")
@click.option(
    "--older-than",
    "older_than_days",
    type=click.IntRange(min=1),
    default=DEFAULT_RETENTION_DAYS,
    show_default=True,
    help="Delete rows older than this many days.",
)
@click.option("--yes", "-y", "force", is_flag=True, help="Skip the confirmation prompt.")
def audit_prune(older_than_days: int, force: bool) -> None:
    """Delete MCP access rows older than the retention period (the prune itself is recorded)."""
    config = Config()
    db = _open(config)
    if db is None:
        click.echo("Nothing to prune (no database yet).")
        return
    try:
        log = AccessLog(db, config.audit_key_path)
        if not force:
            count = log.count_older_than(older_than_days)
            click.confirm(f"Delete {count} MCP access rows older than {older_than_days} days?", abort=True)
        removed = log.prune(older_than_days=older_than_days)
    finally:
        db.close()
    click.echo(f"[OK] Removed {removed} MCP access rows older than {older_than_days} days.")
