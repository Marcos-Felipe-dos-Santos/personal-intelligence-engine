"""Telegram bot: receives, saves before confirming, and tells how each message was filed."""

import io
import json
import logging
import traceback
import urllib.error

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp
from tests.fake_telegram import ME, STRANGER, FakeTelegram

TOKEN = "123456:AAsecretsecretsecret"


@pytest.fixture
def app(tmp_path):
    application = PIEApp(Config(pie_home=tmp_path / "home", extractor_backend="fake"))
    yield application
    application.close()


@pytest.fixture
def telegram():
    return FakeTelegram()


@pytest.fixture
def receiver(app, telegram):
    from personal_intelligence_engine.telegram_bot.receiver import Receiver

    return Receiver(telegram, app, allowed_user_id=ME)


@pytest.fixture
def worker(app, telegram):
    from personal_intelligence_engine.telegram_bot.worker import Worker

    return Worker(telegram, app)


class Stub:
    def __init__(self, error=None, **answer):
        self.error, self.answer = error, answer

    def extract(self, content):
        from personal_intelligence_engine.app.domain.schemas import ExtractionResult

        if self.error:
            raise self.error
        return ExtractionResult(**{"entry_type": "log", "summary": content, "confidence": 0.9, **self.answer})


def _texts(app):
    return [row["content"] for row in app.db.fetchall("SELECT content FROM raw_entries ORDER BY rowid;")]


def test_message_is_saved_acknowledged_and_then_filed(app, telegram, receiver, worker):
    app.extraction._extractor = Stub(types=["decision", "candidate_task"], areas=["casa"], project="Horta")
    telegram.message("trocar a terra dos vasos", message_id=55)

    receiver.poll_once()

    assert _texts(app) == ["trocar a terra dos vasos"]
    assert telegram.last["text"].startswith("Salvo")
    assert telegram.last["reply_to"] == 55

    worker.step()

    assert len(telegram.sent) == 1  # the same message, edited
    text = telegram.last["text"]
    assert "Decisão, Tarefa" in text
    assert "Casa" in text
    assert "Horta" in text


def test_strangers_and_groups_are_ignored(app, telegram, receiver):
    telegram.message("oi", sender=STRANGER)
    telegram.message("oi", chat=-500, kind="group")
    telegram.message("oi", sender=STRANGER, chat=ME)

    receiver.poll_once()

    assert _texts(app) == []
    assert telegram.sent == []


def test_crash_between_saving_and_confirming_does_not_duplicate(app, telegram, receiver):
    from personal_intelligence_engine.telegram_bot.receiver import Receiver

    telegram.message("anotar isto")
    receiver.poll_once()
    # A new process knows no offset, so Telegram delivers the same message again.
    again = Receiver(telegram, app, allowed_user_id=ME)
    again.poll_once()

    assert _texts(app) == ["anotar isto"]
    assert len(telegram.sent) == 1


def test_update_is_confirmed_only_after_it_is_saved(app, telegram, receiver, monkeypatch):
    telegram.message("primeira")
    telegram.message("segunda")
    real = app.captures.capture
    broken = {"on": True}

    def capture(text, **kwargs):
        if broken["on"] and text == "segunda":
            raise OSError("disk full")
        return real(text, **kwargs)

    monkeypatch.setattr(app.captures, "capture", capture)
    with pytest.raises(OSError):
        receiver.poll_once()
    assert receiver.offset == 2  # only the first one is confirmed

    broken["on"] = False
    receiver.poll_once()
    assert _texts(app) == ["primeira", "segunda"]


def test_an_update_that_always_breaks_does_not_block_the_next_ones(app, telegram, receiver, monkeypatch):
    telegram.message("quebra")
    telegram.message("seguinte")
    real = app.captures.capture

    def capture(text, **kwargs):
        if text == "quebra":
            raise TypeError("bug")
        return real(text, **kwargs)

    monkeypatch.setattr(app.captures, "capture", capture)
    for _ in range(receiver.MAX_FAILURES - 1):
        with pytest.raises(TypeError):
            receiver.poll_once()
    receiver.poll_once()

    assert _texts(app) == ["seguinte"]
    assert any("não consegui guardar" in m["text"].lower() for m in telegram.sent)


def test_saving_does_not_depend_on_the_answer(app, telegram, receiver, worker):
    from personal_intelligence_engine.telegram_bot.api import TelegramError

    telegram.message("importante")
    updates = telegram.updates
    telegram.get_updates = lambda offset, timeout: updates if offset is None else []
    telegram.fail_with = TelegramError("offline")
    receiver.poll_once()
    assert _texts(app) == ["importante"]

    with pytest.raises(TelegramError):
        worker.step()
    telegram.fail_with = None
    worker.step()  # filed before; only the answer was missing
    assert "Guardei" in telegram.last["text"]
    assert worker.step() is False
    assert len(telegram.sent) == 1


def test_unsupported_messages_and_edits_are_answered(app, telegram, receiver):
    telegram.message(voice={"file_id": "x"})
    telegram.message(photo=[{"file_id": "x"}], caption="legenda")
    telegram.edited("novo texto", message_id=100)
    telegram.message("nota", message_id=200)
    telegram.edited("nota corrigida", message_id=200)

    receiver.poll_once()

    assert _texts(app) == ["nota"]
    assert len(telegram.sent) == 5
    assert "não guardei" in telegram.sent[0]["text"].lower()
    assert "não guardei" in telegram.sent[1]["text"].lower()
    assert "não foi guardada" in telegram.sent[2]["text"].lower()
    assert "original" in telegram.sent[4]["text"].lower()


def test_ai_offline_is_told_once_and_filed_later(app, telegram, receiver, worker):
    from datetime import UTC, datetime, timedelta

    from personal_intelligence_engine.app.domain.errors import ExtractorError

    app.extraction._extractor = Stub(error=ExtractorError("limit"))
    telegram.message("nota")
    receiver.poll_once()
    now = datetime.now(UTC)

    worker.step(now=now)
    assert "assim que" in telegram.last["text"]
    worker.step(now=now + timedelta(minutes=2))
    app.extraction._extractor = Stub()
    worker.step(now=now + timedelta(hours=1))

    assert "Guardei" in telegram.last["text"]
    assert len(telegram.sent) == 1


def test_doubts_are_asked(app, telegram, receiver, worker):
    app.extraction._extractor = Stub(project="Barco", extra={"doubts": ["no_area", "new_project"]})
    telegram.message("nota")
    receiver.poll_once()
    worker.step()

    assert "dúvida" in telegram.last["text"].lower()
    assert "Barco" in telegram.last["text"]


def test_private_text_is_not_repeated_in_the_chat(app, telegram, receiver, worker):
    telegram.message("privado: resultado do exame")
    receiver.poll_once()
    worker.step()

    assert "privad" in telegram.last["text"].lower()
    assert "exame" not in telegram.last["text"]


def test_channel_health_is_recorded(app, receiver, telegram):
    from personal_intelligence_engine.telegram_bot.api import TelegramError

    receiver.poll_once()
    state = app.captures_repo.channels()[0]
    assert (state["channel"], state["last_error"]) == ("telegram", None)
    assert state["last_ok_at"]

    receiver.note_error(TelegramError("offline"))
    assert app.captures_repo.channels()[0]["last_error"] == "offline"


def test_token_never_leaks(monkeypatch, caplog):
    from personal_intelligence_engine.telegram_bot import api as api_module

    caplog.set_level(logging.DEBUG)
    api = api_module.TelegramAPI(TOKEN)
    url = f"https://api.telegram.org/bot{TOKEN}/getMe"
    body = io.BytesIO(json.dumps({"ok": False, "description": "Unauthorized"}).encode())
    failures = [
        urllib.error.HTTPError(url, 401, f"bad {url}", {}, body),
        urllib.error.URLError(f"cannot open {url}"),
        ValueError(f"unknown url type: {url}"),
        TimeoutError(url),
    ]
    for failure in failures:

        def fail(*args, failure=failure, **kwargs):
            raise failure

        monkeypatch.setattr(api_module.urllib.request, "urlopen", fail)
        with pytest.raises(api_module.TelegramError) as caught:
            api.get_me()
        shown = "".join(traceback.format_exception(caught.value)) + repr(caught.value) + repr(api) + str(vars(caught.value))
        assert "secret" not in shown
    assert "secret" not in caplog.text


def test_settings_are_required_and_not_echoed(monkeypatch):
    from personal_intelligence_engine.telegram_bot.settings import BotSettings

    monkeypatch.delenv("PIE_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("PIE_TELEGRAM_ALLOWED_USER_ID", raising=False)
    with pytest.raises(ValueError, match="PIE_TELEGRAM_BOT_TOKEN"):
        BotSettings.from_env()
    monkeypatch.setenv("PIE_TELEGRAM_BOT_TOKEN", "isto nao e um token secreto")
    with pytest.raises(ValueError) as caught:
        BotSettings.from_env()
    assert "secreto" not in str(caught.value)
    monkeypatch.setenv("PIE_TELEGRAM_BOT_TOKEN", TOKEN)
    with pytest.raises(ValueError, match="PIE_TELEGRAM_ALLOWED_USER_ID"):
        BotSettings.from_env()
    monkeypatch.setenv("PIE_TELEGRAM_ALLOWED_USER_ID", "7")
    settings = BotSettings.from_env()
    assert settings.allowed_user_id == 7
    assert "secret" not in repr(settings)


def test_running_bot_receives_and_files_in_separate_threads(tmp_path, telegram):
    import threading
    import time

    from personal_intelligence_engine.telegram_bot.run import run_bot

    config = Config(pie_home=tmp_path / "home", extractor_backend="fake")
    telegram.message("Decidi usar SQLite")
    served = telegram.get_updates

    def get_updates(offset, timeout):
        updates = served(offset, timeout)
        if not updates:
            time.sleep(0.02)
        return updates

    telegram.get_updates = get_updates
    stop = threading.Event()
    bot = threading.Thread(target=run_bot, args=(config, telegram, ME, stop))
    bot.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not (telegram.sent and "Guardei" in telegram.last["text"]):
        time.sleep(0.02)
    stop.set()
    bot.join(timeout=10)

    assert not bot.is_alive()
    assert "Decisão" in telegram.last["text"]
