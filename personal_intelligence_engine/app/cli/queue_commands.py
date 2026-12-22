"""`pie queue` commands: the captures waiting to be categorized."""

from __future__ import annotations

import click

from personal_intelligence_engine.app.main import PIEApp


@click.group(name="queue")
def queue_group() -> None:
    """Captured messages waiting for the AI to categorize them."""


@queue_group.command(name="status")
def queue_status() -> None:
    """Show how many captures are waiting (never their text)."""
    app = PIEApp()
    try:
        status = app.queue.status()
    finally:
        app.close()
    click.echo(f"Waiting: {status['waiting']}")
    click.echo(f"Failed:  {status['failed']}")
    click.echo(f"Done:    {status['done']}")
    if status["oldest_waiting"]:
        click.echo(f"Oldest waiting since: {status['oldest_waiting']}")
    if status["last_error"]:
        click.echo(f"Last error: {status['last_error']}")
    if status["failed"]:
        click.echo("Use 'pie entries failed' and 'pie entries retry <id>' for the failed ones.")


@queue_group.command(name="run")
@click.option("--once", is_flag=True, help="Process a single item.")
def queue_run(once: bool) -> None:
    """Categorize the captures that are due now, then exit."""
    app = PIEApp()
    counts = {"done": 0, "queued": 0, "failed": 0}
    try:
        while (item := app.queue.process_next()) is not None:
            counts[item.state] += 1
            if once:
                break
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        app.close()
    click.echo(f"Categorized: {counts['done']}")
    if counts["queued"]:
        click.echo(f"Will be tried again later: {counts['queued']}")
    if counts["failed"]:
        click.echo(f"Gave up: {counts['failed']}")
