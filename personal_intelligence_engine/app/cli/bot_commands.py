"""`pie bot` commands: run and set up the Telegram bot."""

from __future__ import annotations

import click

from personal_intelligence_engine.telegram_bot.api import TelegramAPI, TelegramError
from personal_intelligence_engine.telegram_bot.settings import BotSettings


@click.group(name="bot")
def bot_group() -> None:
    """Telegram bot that captures diary entries."""


@bot_group.command(name="run")
def bot_run() -> None:
    """Run the bot until interrupted (same as 'pie-bot')."""
    from personal_intelligence_engine.telegram_bot.run import main

    main()


@bot_group.command(name="check")
def bot_check() -> None:
    """Check the settings and that Telegram accepts the token."""
    try:
        settings = BotSettings.from_env()
        me = TelegramAPI(settings.token).get_me()
    except (ValueError, TelegramError) as exc:
        raise click.ClickException(str(exc)) from None
    click.echo(f"[OK] Bot @{me.get('username')} answers only to user {settings.allowed_user_id}.")


@bot_group.command(name="whoami")
def bot_whoami() -> None:
    """Show the id of whoever wrote to the bot, for PIE_TELEGRAM_ALLOWED_USER_ID.

    Send any message to the bot first. Nothing is saved or confirmed here.
    """
    try:
        updates = TelegramAPI(BotSettings.token_from_env()).get_updates(None, 0)
    except (ValueError, TelegramError) as exc:
        raise click.ClickException(str(exc)) from None
    people = {}
    for update in updates:
        sender = (update.get("message") or {}).get("from")
        if sender:
            people[sender["id"]] = sender.get("first_name", "")
    if not people:
        click.echo("No messages yet. Write something to the bot in Telegram and run this again.")
    for user_id, name in people.items():
        click.echo(f"{user_id}  {name}")
