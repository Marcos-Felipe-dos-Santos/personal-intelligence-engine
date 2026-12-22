"""The few Telegram Bot API methods the bot needs.

The token is part of every URL, so no error, log or repr may carry a URL:
exceptions are rebuilt from known fields and raised `from None`.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

_API = "https://api.telegram.org"
_REQUEST_TIMEOUT = 20.0
MAX_TEXT = 4000  # the API limit is 4096
Keyboard = list[list[dict[str, str]]]


class TelegramError(RuntimeError):
    """A call failed. `code` is Telegram's error code, or None when it could not be reached."""

    def __init__(self, message: str, *, code: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class TelegramAPI:
    def __init__(self, token: str) -> None:
        self.__token = token

    @property
    def bot_id(self) -> str:
        """The bot's public id, the part of the token before the colon."""
        return self.__token.partition(":")[0]

    def __repr__(self) -> str:
        return "TelegramAPI(token hidden)"

    def get_me(self) -> dict:
        return self._call("getMe")

    def get_updates(self, offset: int | None, timeout: int) -> list[dict]:
        """Wait up to `timeout` seconds for updates; asking with an offset confirms the earlier ones."""
        params: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "edited_message", "callback_query"],
        }
        if offset is not None:
            params["offset"] = offset
        return self._call("getUpdates", params, timeout=timeout + _REQUEST_TIMEOUT)

    def send_message(
        self, chat_id: int, text: str, *, reply_to: int | None = None, keyboard: Keyboard | None = None
    ) -> int:
        params = self._message(chat_id, text, keyboard)
        if reply_to is not None:
            params["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        return self._call("sendMessage", params)["message_id"]

    def edit_message(self, chat_id: int, message_id: int, text: str, *, keyboard: Keyboard | None = None) -> None:
        try:
            self._call("editMessageText", {**self._message(chat_id, text, keyboard), "message_id": message_id})
        except TelegramError as exc:
            if "not modified" not in str(exc):
                raise

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:200]})

    @staticmethod
    def _message(chat_id: int, text: str, keyboard: Keyboard | None) -> dict[str, Any]:
        # Plain text, no parse_mode: what the person wrote can never become markup.
        return {
            "chat_id": chat_id,
            "text": text[:MAX_TEXT],
            "link_preview_options": {"is_disabled": True},
            "reply_markup": {"inline_keyboard": keyboard or []},
        }

    def _call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = _REQUEST_TIMEOUT) -> Any:
        error: TelegramError
        try:
            request = urllib.request.Request(
                f"{_API}/bot{self.__token}/{method}",
                data=json.dumps(params or {}, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = json.loads(response.read())
            if isinstance(body, dict) and body.get("ok"):
                return body["result"]
            error = self._refused(method, body, None)
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read())
            except (OSError, ValueError):
                body = None
            error = self._refused(method, body, exc.code)
        except (OSError, ValueError) as exc:
            error = TelegramError(f"{method}: Telegram could not be reached ({type(exc).__name__})")
        raise error from None

    def _refused(self, method: str, body: Any, status: int | None) -> TelegramError:
        body = body if isinstance(body, dict) else {}
        description = str(body.get("description") or "no detail").replace(self.__token, "[token]")
        parameters = body.get("parameters") or {}
        return TelegramError(
            f"{method}: {description}",
            code=body.get("error_code") or status,
            retry_after=parameters.get("retry_after"),
        )
