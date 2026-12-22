"""Bot settings, read from the environment ($PIE_HOME/.env)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

_TOKEN = re.compile(r"\d+:[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class BotSettings:
    token: str = field(repr=False)
    allowed_user_id: int

    @classmethod
    def from_env(cls) -> BotSettings:
        """Both settings are required: a bot without an owner would answer anyone."""
        token = cls.token_from_env()
        raw_id = os.getenv("PIE_TELEGRAM_ALLOWED_USER_ID", "").strip()
        if not raw_id.isdigit() or int(raw_id) == 0:
            raise ValueError("Set PIE_TELEGRAM_ALLOWED_USER_ID to your numeric Telegram id ('pie bot whoami' shows it).")
        return cls(token=token, allowed_user_id=int(raw_id))

    @staticmethod
    def token_from_env() -> str:
        token = os.getenv("PIE_TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            raise ValueError("Set PIE_TELEGRAM_BOT_TOKEN in $PIE_HOME/.env (create the bot with @BotFather).")
        if not _TOKEN.fullmatch(token):
            raise ValueError("PIE_TELEGRAM_BOT_TOKEN does not look like a bot token; copy it again from @BotFather.")
        return token
