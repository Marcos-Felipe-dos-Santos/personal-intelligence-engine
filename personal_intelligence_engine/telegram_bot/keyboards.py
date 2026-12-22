"""Buttons under an entry. A button carries an action, the entry it is about and, sometimes, a value.

Telegram allows 64 bytes per button: two for the action, 36 for the entry's
UUID and up to 16 for a type or an area id. Projects have free names, so they
go by position in a list the bot remembers.
"""

from __future__ import annotations

from personal_intelligence_engine.app.domain.types import EntryType
from personal_intelligence_engine.telegram_bot.api import Keyboard
from personal_intelligence_engine.telegram_bot.texts import TYPE_LABELS

CONFIRM, DELETE, RESTORE, BACK, SAVE = "ok", "d", "u", "b", "s"
TYPES, TOGGLE_TYPE = "t", "T"
AREAS, TOGGLE_AREA = "a", "A"
PROJECTS, SET_PROJECT, NO_PROJECT, OTHER_PROJECT = "p", "P", "pn", "po"

_PER_ROW = 3


def data(action: str, raw_entry_id: str, value: str = "") -> str:
    return f"{action}:{raw_entry_id}" + (f":{value}" if value else "")


def parse(text: str) -> tuple[str, str, str]:
    """Split button data into (action, entry, value); missing parts are empty."""
    action, _, rest = text.partition(":")
    raw_entry_id, _, value = rest.partition(":")
    return action, raw_entry_id, value


def _button(text: str, callback_data: str) -> dict[str, str]:
    return {"text": text, "callback_data": callback_data}


def _rows(buttons: list[dict[str, str]], per_row: int = _PER_ROW) -> Keyboard:
    return [buttons[i : i + per_row] for i in range(0, len(buttons), per_row)]


def entry(item: dict) -> Keyboard:
    """What can be done with a filed entry."""
    raw_id = item["entry_id"]
    confirm = [[_button("✅ Está certo", data(CONFIRM, raw_id))]] if item["validation_status"] == "needs_review" else []
    return [
        *confirm,
        [
            _button("Tipo", data(TYPES, raw_id)),
            _button("Área", data(AREAS, raw_id)),
            _button("Projeto", data(PROJECTS, raw_id)),
        ],
        [_button("Apagar", data(DELETE, raw_id))],
    ]


def deleted(raw_entry_id: str) -> Keyboard:
    return [[_button("Desfazer", data(RESTORE, raw_entry_id))]]


def types(raw_entry_id: str, selected: list[str]) -> Keyboard:
    options = [(member.value, TYPE_LABELS[member]) for member in EntryType]
    return _choices(raw_entry_id, TOGGLE_TYPE, options, selected)


def areas(raw_entry_id: str, available: list[dict], selected: list[str]) -> Keyboard:
    return _choices(raw_entry_id, TOGGLE_AREA, [(area["id"], area["name"]) for area in available], selected)


def _choices(raw_entry_id: str, action: str, options: list[tuple[str, str]], selected: list[str]) -> Keyboard:
    buttons = [
        _button(f"✓ {label}" if value in selected else label, data(action, raw_entry_id, value))
        for value, label in options
    ]
    return [
        *_rows(buttons),
        [_button("Pronto", data(SAVE, raw_entry_id)), _button("Voltar", data(BACK, raw_entry_id))],
    ]


def projects(raw_entry_id: str, names: list[str]) -> Keyboard:
    buttons = [_button(name[:40], data(SET_PROJECT, raw_entry_id, str(i))) for i, name in enumerate(names)]
    return [
        *_rows(buttons, 2),
        [_button("Outro…", data(OTHER_PROJECT, raw_entry_id)), _button("Sem projeto", data(NO_PROJECT, raw_entry_id))],
        [_button("Voltar", data(BACK, raw_entry_id))],
    ]
