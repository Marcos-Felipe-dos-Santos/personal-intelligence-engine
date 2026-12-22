"""Categorizes what was received and tells the person how it was filed."""

from __future__ import annotations

import logging
import threading
from datetime import datetime

from personal_intelligence_engine.app.main import PIEApp
from personal_intelligence_engine.app.repositories.captures_repository import FAILED, QUEUED
from personal_intelligence_engine.telegram_bot import keyboards, texts
from personal_intelligence_engine.telegram_bot.api import Keyboard, TelegramAPI, TelegramError
from personal_intelligence_engine.telegram_bot.corrections import area_names
from personal_intelligence_engine.telegram_bot.receiver import CHANNEL

logger = logging.getLogger(__name__)


class Worker:
    def __init__(self, api: TelegramAPI, app: PIEApp, *, answering: threading.RLock | None = None) -> None:
        self._api = api
        self._app = app
        self._answering = answering or threading.RLock()  # see Receiver

    def step(self, *, now: datetime | None = None) -> bool:
        """File one capture, then send every answer still owed. Returns whether there was anything to do.

        Answers are marked as sent one by one, so a crash or a network failure
        only delays them.
        """
        item = self._app.queue.process_next(now=now)
        with self._answering:
            if item is not None and item.state == QUEUED:
                self._tell_waiting(item.raw_entry_id)
            owed = self._app.captures_repo.unanswered(CHANNEL)
            for capture in owed:
                self._answer(capture)
        return item is not None or bool(owed)

    def _tell_waiting(self, raw_entry_id: str) -> None:
        capture = self._app.captures_repo.get_with_reply(raw_entry_id)
        if capture is None or capture["reply"].get("told_waiting"):
            return
        try:
            self._show(capture, texts.WAITING)
        except TelegramError as exc:
            logger.warning("waiting notice not sent: %s", exc)
            return
        self._app.captures_repo.set_reply(raw_entry_id, "told_waiting", True)

    def _answer(self, capture: dict) -> None:
        entry = self._app.entry_for_raw(capture["raw_entry_id"])
        if capture["state"] == FAILED or entry is None:
            self._show(capture, texts.FAILED)
        else:
            self._show(capture, texts.filed(entry, area_names(self._app)), keyboards.entry(entry))
        self._app.captures_repo.set_reply(capture["raw_entry_id"], "answered", True)

    def _show(self, capture: dict, text: str, keyboard: Keyboard | None = None) -> None:
        """Turn the "saved" message into this text, or send a new one if it cannot be edited."""
        reply = capture["reply"]
        if reply.get("answer_id") is not None:
            try:
                self._api.edit_message(reply["chat_id"], reply["answer_id"], text, keyboard=keyboard)
                return
            except TelegramError as exc:
                if exc.code != 400:  # 400: the message is gone or too old
                    raise
        answer_id = self._api.send_message(reply["chat_id"], text, reply_to=reply["message_id"], keyboard=keyboard)
        self._app.captures_repo.set_reply(capture["raw_entry_id"], "answer_id", answer_id)
