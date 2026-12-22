"""Handles button presses: correct, confirm, delete and restore entries.

Choices in progress are kept in memory, per message: if the bot restarts, the
person just opens the menu again. Only "Pronto" writes, once, as a human edit,
which reprocessing never overrides.
"""

from __future__ import annotations

import logging

from personal_intelligence_engine.app.domain.taxonomy import MAX_AREAS, MAX_PROJECT_CHARS, MAX_TYPES
from personal_intelligence_engine.app.domain.types import EntryType
from personal_intelligence_engine.app.main import PIEApp
from personal_intelligence_engine.telegram_bot import keyboards, texts
from personal_intelligence_engine.telegram_bot.api import Keyboard, TelegramAPI, TelegramError

logger = logging.getLogger(__name__)

CHANNEL = "telegram"
_MAX_PROJECTS = 8


class Corrections:
    def __init__(self, api: TelegramAPI, app: PIEApp) -> None:
        self._api = api
        self._app = app
        self._drafts: dict[int, tuple[str, list[str]]] = {}  # message -> ("types" or "areas", chosen)
        self._projects: dict[int, list[str]] = {}  # message -> names shown in its buttons
        self._prompts: dict[int, tuple[str, int]] = {}  # question message -> (entry, entry message)

    def on_tap(self, query: dict) -> None:
        """Handle one button press and always answer it, so the button stops spinning."""
        message = query.get("message") or {}
        action, raw_entry_id, value = keyboards.parse(query.get("data") or "")
        notice = ""
        if message.get("message_id") is not None:
            entry = self._app.entry_for_raw(raw_entry_id)
            if entry is None or (entry["deleted"] and action != keyboards.RESTORE):
                notice = texts.GONE
            else:
                try:
                    notice = self._act(action, entry, value, message["chat"]["id"], message["message_id"])
                except ValueError as exc:  # refused by a rule; trying again would not help
                    logger.warning("correction refused (%s)", type(exc).__name__)
                    notice = texts.REFUSED
        try:
            self._api.answer_callback(query["id"], notice)
        except TelegramError as exc:  # too old to answer; the action itself was done
            logger.warning("button not answered: %s", exc)

    def on_project_name(self, message: dict) -> bool:
        """Whether this message answers the question about the project name; if so, apply it."""
        question = message.get("reply_to_message") or {}
        if not str(question.get("text", "")).startswith(texts.ASK_PROJECT):
            return False
        chat_id = message["chat"]["id"]
        raw_entry_id, entry_message = self._prompts.get(question["message_id"], ("", 0))
        name = " ".join(message["text"].split())[:MAX_PROJECT_CHARS]
        entry = self._app.entry_for_raw(raw_entry_id) if raw_entry_id else None
        if entry is None or entry["deleted"]:
            self._edit(chat_id, question["message_id"], texts.ASK_AGAIN, [])
            return True
        self._save(entry, project=name)
        del self._prompts[question["message_id"]]  # only now: a busy database repeats the update
        for message_id in (entry_message, question["message_id"]):
            self._show_entry(entry["entry_id"], chat_id, message_id)
        return True

    # --- actions ------------------------------------------------------------------------

    def _act(self, action: str, entry: dict, value: str, chat_id: int, message_id: int) -> str:
        """Do what a button says; return a short notice for the person, usually empty."""
        raw_id = entry["entry_id"]
        structured_id = entry["structured_entry_id"]
        match action:
            case keyboards.TYPES | keyboards.AREAS:
                kind = "types" if action == keyboards.TYPES else "areas"
                self._drafts[message_id] = (kind, list(entry[kind]))
                self._show_choices(raw_id, chat_id, message_id)
            case keyboards.TOGGLE_TYPE | keyboards.TOGGLE_AREA:
                return self._toggle("types" if action == keyboards.TOGGLE_TYPE else "areas", entry, value, chat_id, message_id)
            case keyboards.SAVE:
                kind, chosen = self._drafts.get(message_id, ("", []))
                if kind == "types" and not chosen:
                    return texts.NEEDS_TYPE
                if kind:
                    self._save(entry, **{kind: chosen})
                self._show_entry(raw_id, chat_id, message_id)
            case keyboards.PROJECTS:
                self._projects[message_id] = self._app.entries_repo.known_projects(_MAX_PROJECTS)
                keyboard = keyboards.projects(raw_id, self._projects[message_id])
                self._edit(chat_id, message_id, texts.CHOOSE_PROJECT, keyboard)
            case keyboards.SET_PROJECT:
                names = self._projects.get(message_id, [])
                if not value.isdigit() or int(value) >= len(names):
                    self._show_entry(raw_id, chat_id, message_id)
                    return texts.ASK_AGAIN
                self._save(entry, project=names[int(value)])
                self._show_entry(raw_id, chat_id, message_id)
            case keyboards.NO_PROJECT:
                self._save(entry, project="")
                self._show_entry(raw_id, chat_id, message_id)
            case keyboards.OTHER_PROJECT:
                question = self._api.send_message(chat_id, texts.ASK_PROJECT_FULL, reply_to=message_id)
                self._prompts[question] = (raw_id, message_id)
            case keyboards.CONFIRM:
                self._app.approve_review_entry(structured_id)
                self._show_entry(raw_id, chat_id, message_id)
            case keyboards.DELETE:
                self._app.delete_entry(structured_id, method=CHANNEL)
                self._drafts.pop(message_id, None)
                self._edit(chat_id, message_id, texts.DELETED, keyboards.deleted(raw_id))
            case keyboards.RESTORE:
                if entry["deleted"]:
                    self._app.restore_entry(structured_id, method=CHANNEL)
                self._show_entry(raw_id, chat_id, message_id)
            case keyboards.BACK:
                self._show_entry(raw_id, chat_id, message_id)
            case _:
                return texts.ASK_AGAIN
        return ""

    def _toggle(self, kind: str, entry: dict, value: str, chat_id: int, message_id: int) -> str:
        known = (
            [member.value for member in EntryType] if kind == "types" else [area["id"] for area in self._area_choices(entry["areas"])]
        )
        if value not in known:
            return texts.ASK_AGAIN
        draft_kind, chosen = self._drafts.get(message_id, (kind, []))
        if message_id not in self._drafts or draft_kind != kind:  # the bot restarted since the menu was opened
            chosen = list(entry[kind])
        if value in chosen:
            chosen = [item for item in chosen if item != value]
        elif len(chosen) >= (MAX_TYPES if kind == "types" else MAX_AREAS):
            return texts.TOO_MANY
        else:
            chosen = [*chosen, value]
        self._drafts[message_id] = (kind, chosen)
        self._show_choices(entry["entry_id"], chat_id, message_id)
        return ""

    def _save(self, entry: dict, **fields: object) -> None:
        """Record a correction. Someone who corrects an entry has looked at it, so it leaves review."""
        self._app.edit_review_entry(entry["structured_entry_id"], **fields)
        self._app.approve_review_entry(entry["structured_entry_id"])

    def _area_choices(self, current: list[str]) -> list[dict]:
        """Active areas, plus archived ones the entry already has, so they can be unmarked."""
        return [a for a in self._app.areas.list(include_archived=True) if a["active"] or a["id"] in current]

    # --- what the message shows ---------------------------------------------------------

    def _show_choices(self, raw_entry_id: str, chat_id: int, message_id: int) -> None:
        kind, chosen = self._drafts[message_id]
        if kind == "types":
            self._edit(chat_id, message_id, texts.CHOOSE_TYPES, keyboards.types(raw_entry_id, chosen))
        else:
            entry = self._app.entry_for_raw(raw_entry_id)
            assert entry is not None
            keyboard = keyboards.areas(raw_entry_id, self._area_choices(entry["areas"]), chosen)
            self._edit(chat_id, message_id, texts.CHOOSE_AREAS, keyboard)

    def _show_entry(self, raw_entry_id: str, chat_id: int, message_id: int) -> None:
        self._drafts.pop(message_id, None)
        self._projects.pop(message_id, None)
        entry = self._app.entry_for_raw(raw_entry_id)
        assert entry is not None
        self._edit(chat_id, message_id, texts.filed(entry, area_names(self._app)), keyboards.entry(entry))

    def _edit(self, chat_id: int, message_id: int, text: str, keyboard: Keyboard) -> None:
        try:
            self._api.edit_message(chat_id, message_id, text, keyboard=keyboard)
        except TelegramError as exc:  # what was asked is already saved
            logger.warning("message not updated: %s", exc)


def area_names(app: PIEApp) -> dict[str, str]:
    """Names by id, archived areas included, since old entries keep them."""
    return {area["id"]: area["name"] for area in app.areas.list(include_archived=True)}
