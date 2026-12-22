"""Receives updates and saves messages. An update is confirmed only after it was handled."""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import UTC, datetime

from personal_intelligence_engine.app.main import PIEApp
from personal_intelligence_engine.telegram_bot import texts
from personal_intelligence_engine.telegram_bot.api import Keyboard, TelegramAPI, TelegramError
from personal_intelligence_engine.telegram_bot.corrections import CHANNEL, Corrections
from personal_intelligence_engine.telegram_bot.lookups import Lookups

logger = logging.getLogger(__name__)

POLL_SECONDS = 25


class Receiver:
    MAX_FAILURES = 5

    def __init__(
        self,
        api: TelegramAPI,
        app: PIEApp,
        *,
        allowed_user_id: int,
        wake_worker: threading.Event | None = None,
        answering: threading.RLock | None = None,
    ) -> None:
        self._api = api
        self._app = app
        self._allowed = allowed_user_id
        self._wake_worker = wake_worker or threading.Event()
        # Shared with the worker, so a quick result waits for the "saved" message it will replace.
        self._answering = answering or threading.RLock()
        self._corrections = Corrections(api, app)
        self._lookups = Lookups(app)
        # Asking for updates from `offset` confirms the ones before it. A new
        # process starts without one and gets again whatever was not confirmed.
        self.offset: int | None = None
        self._failures: tuple[int, int] = (0, 0)  # update id, times it failed

    def poll_once(self) -> None:
        """Wait for updates and handle them in order; raises on the first that fails, to try it again."""
        for update in self._api.get_updates(self.offset, POLL_SECONDS):
            update_id = update["update_id"]
            try:
                self._handle(update)
            except Exception as exc:
                if not self._give_up_on(update_id, exc):
                    raise
                logger.error("update skipped after %d failures (%s)", self.MAX_FAILURES, type(exc).__name__)
                self._say(self._allowed, texts.NOT_SAVED)
            self.offset = update_id + 1
        self._app.captures_repo.channel_ok(CHANNEL, datetime.now(UTC))

    def note_error(self, error: Exception) -> None:
        """Record a failed poll for `pie doctor`."""
        detail = str(error) if isinstance(error, TelegramError) else type(error).__name__
        self._app.captures_repo.channel_error(CHANNEL, detail, datetime.now(UTC))

    def _give_up_on(self, update_id: int, exc: Exception) -> bool:
        """Whether to skip an update that keeps failing. Never for storage problems: those pass, the text would not."""
        previous, times = self._failures
        times = times + 1 if previous == update_id else 1
        self._failures = (update_id, times)
        return times >= self.MAX_FAILURES and not isinstance(exc, OSError | sqlite3.Error)

    def _handle(self, update: dict) -> None:
        for kind, handler in (("message", self._on_message), ("edited_message", self._on_edit)):
            message = update.get(kind)
            if message is not None:
                if self._is_owner(message.get("from"), message.get("chat")):
                    handler(message)
                else:
                    logger.warning("ignored a message from someone else")
                return
        query = update.get("callback_query")
        if query is not None:
            if self._is_owner(query.get("from"), (query.get("message") or {}).get("chat")):
                self._corrections.on_tap(query)
            else:
                logger.warning("ignored a button pressed by someone else")

    def _is_owner(self, sender: dict | None, chat: dict | None) -> bool:
        """The configured person, in their private chat with the bot."""
        return (
            sender is not None
            and chat is not None
            and sender.get("id") == self._allowed
            and chat.get("type") == "private"
            and chat.get("id") == self._allowed
        )

    def _on_message(self, message: dict) -> None:
        chat_id, message_id = message["chat"]["id"], message["message_id"]
        text = message.get("text")
        if text is None or not text.strip():
            self._say(chat_id, texts.UNSUPPORTED, reply_to=message_id)
        elif self._corrections.on_project_name(message):
            pass
        elif text.startswith("/"):
            for answer, keyboard in self._lookups.answer(text):
                self._say(chat_id, answer, reply_to=message_id, keyboard=keyboard)
        else:
            self._capture(chat_id, message_id, text)

    def _on_edit(self, message: dict) -> None:
        self._say(message["chat"]["id"], texts.EDITED, reply_to=message["message_id"])

    def _capture(self, chat_id: int, message_id: int, text: str) -> None:
        reply = {"chat_id": chat_id, "message_id": message_id}
        # Each bot numbers its messages from the start, so the bot is part of the id.
        external_id = f"{self._api.bot_id}:{chat_id}:{message_id}"
        with self._answering:
            captured = self._app.captures.capture(
                text, channel=CHANNEL, external_id=external_id, reply=reply
            )
            if captured.created:
                answer_id = self._say(chat_id, texts.SAVED, reply_to=message_id)
                if answer_id is not None:
                    self._app.captures_repo.set_reply(captured.raw_entry_id, "answer_id", answer_id)
        self._wake_worker.set()

    def _say(
        self, chat_id: int, text: str, *, reply_to: int | None = None, keyboard: Keyboard | None = None
    ) -> int | None:
        """Send a message; not being able to is logged, never raised: what matters is already saved."""
        try:
            return self._api.send_message(chat_id, text, reply_to=reply_to, keyboard=keyboard)
        except TelegramError as exc:
            logger.warning("answer not sent: %s", exc)
            return None
