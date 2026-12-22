"""A Telegram that lives in memory, for the bot tests."""

from __future__ import annotations

ME = 7
STRANGER = 99


class FakeTelegram:
    """Same methods as telegram_bot.api.TelegramAPI; records what the bot sends."""

    bot_id = "1"

    def __init__(self) -> None:
        self.updates: list[dict] = []
        self.sent: list[dict] = []  # messages as they look now, after edits
        self.answers: list[dict] = []
        self.fail_with: Exception | None = None
        self._next_id = 1000

    # --- what the bot calls

    def get_updates(self, offset, timeout):
        self._maybe_fail()
        return [update for update in self.updates if offset is None or update["update_id"] >= offset]

    def send_message(self, chat_id, text, *, reply_to=None, keyboard=None):
        self._maybe_fail()
        self._next_id += 1
        self.sent.append(
            {"message_id": self._next_id, "chat_id": chat_id, "text": text, "reply_to": reply_to, "keyboard": keyboard}
        )
        return self._next_id

    def edit_message(self, chat_id, message_id, text, *, keyboard=None):
        self._maybe_fail()
        found = next(m for m in self.sent if m["message_id"] == message_id and m["chat_id"] == chat_id)
        found.update(text=text, keyboard=keyboard)

    def answer_callback(self, callback_id, text=""):
        self._maybe_fail()
        self.answers.append({"id": callback_id, "text": text})

    def _maybe_fail(self):
        if self.fail_with is not None:
            raise self.fail_with

    # --- what the person does

    def _update(self, **content) -> dict:
        update = {"update_id": len(self.updates) + 1, **content}
        self.updates.append(update)
        return update

    def message(self, text=None, *, sender=ME, chat=None, kind="private", message_id=None, **extra) -> dict:
        body = {
            "message_id": message_id or 100 + len(self.updates),
            "from": {"id": sender},
            "chat": {"id": chat or sender, "type": kind},
            **extra,
        }
        if text is not None:
            body["text"] = text
        return self._update(message=body)

    def edited(self, text, *, message_id) -> dict:
        body = {"message_id": message_id, "from": {"id": ME}, "chat": {"id": ME, "type": "private"}, "text": text}
        return self._update(edited_message=body)

    def tap(self, label, *, sender=ME, message=None) -> dict:
        """Press the button whose text contains `label`, on the last message by default."""
        message = message or self.sent[-1]
        data = next(b["callback_data"] for row in message["keyboard"] for b in row if label in b["text"])
        return self.tap_data(data, sender=sender, message=message)

    def tap_data(self, data, *, sender=ME, message=None) -> dict:
        message = message or self.sent[-1]
        return self._update(
            callback_query={
                "id": f"cb{len(self.updates)}",
                "from": {"id": sender},
                "data": data,
                "message": {"message_id": message["message_id"], "chat": {"id": message["chat_id"], "type": "private"}},
            }
        )

    @property
    def last(self) -> dict:
        return self.sent[-1]
