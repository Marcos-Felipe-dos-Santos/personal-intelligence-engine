"""`pie areas` commands: the user's list of life areas."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import click

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.repositories.database import Database
from personal_intelligence_engine.app.services.areas_service import AreasService


@contextmanager
def _areas() -> Iterator[AreasService]:
    config = Config()
    config.ensure_dirs()
    db = Database(config)
    try:
        db.run_migrations()
        yield AreasService(db)
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        db.close()


@click.group(name="areas")
def areas_group() -> None:
    """Life areas used to classify entries (health, work, home...)."""


@areas_group.command(name="list")
@click.option("--all", "include_archived", is_flag=True, help="Include archived areas.")
def areas_list(include_archived: bool) -> None:
    """List the areas."""
    with _areas() as areas:
        for area in areas.list(include_archived=include_archived):
            archived = "" if area["active"] else "  [archived]"
            click.echo(f"{area['id']:<17} {area['name']}{archived}" + (f" -- {area['description']}" if area["description"] else ""))


@areas_group.command(name="add")
@click.argument("name")
@click.option("--description", default="", help="What belongs here; it helps the AI choose.")
def areas_add(name: str, description: str) -> None:
    """Create an area (or bring back an archived one)."""
    with _areas() as areas:
        area = areas.add(name, description)
        click.echo(f"[OK] Area {area['id']} ({area['name']}) is available.")


@areas_group.command(name="rename")
@click.argument("area")
@click.argument("name")
def areas_rename(area: str, name: str) -> None:
    """Rename an area; entries that use it follow."""
    with _areas() as areas:
        renamed = areas.rename(area, name)
        click.echo(f"[OK] Area {renamed['id']} is now called {renamed['name']}.")


@areas_group.command(name="archive")
@click.argument("area")
def areas_archive(area: str) -> None:
    """Stop using an area; entries that already have it keep it."""
    with _areas() as areas:
        archived = areas.archive(area)
        click.echo(f"[OK] Area {archived['id']} ({archived['name']}) archived.")
