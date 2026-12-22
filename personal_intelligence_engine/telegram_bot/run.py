"""Run the bot: one thread receives, another categorizes and answers, each with its own database connection."""

from __future__ import annotations

import logging
import signal
import sys
import threading

from personal_intelligence_engine.app.config import Config, load_environment
from personal_intelligence_engine.app.main import PIEApp
from personal_intelligence_engine.storage.filesystem import apply_private_umask
from personal_intelligence_engine.telegram_bot.api import TelegramAPI, TelegramError
from personal_intelligence_engine.telegram_bot.receiver import Receiver
from personal_intelligence_engine.telegram_bot.settings import BotSettings
from personal_intelligence_engine.telegram_bot.worker import Worker

logger = logging.getLogger(__name__)

_IDLE_SECONDS = 20.0
_MAX_WAIT = 60.0
_TOKEN_REFUSED = (401, 404)


def run_bot(config: Config, api: TelegramAPI, allowed_user_id: int, stop: threading.Event) -> None:
    """Receive and answer until `stop` is set. Raises TelegramError if Telegram refuses the token."""
    PIEApp(config).close()  # migrate once, before two threads open the database
    wake, answering = threading.Event(), threading.RLock()
    worker = threading.Thread(target=_work, args=(config, api, wake, answering, stop), name="pie-worker", daemon=True)
    worker.start()
    app = PIEApp(config)
    try:
        _receive(Receiver(api, app, allowed_user_id=allowed_user_id, wake_worker=wake, answering=answering), stop)
    finally:
        stop.set()
        wake.set()
        app.close()
        # An entry being categorized is taken again after its lease, so there is no need to wait for it.
        worker.join(timeout=5)


def _receive(receiver: Receiver, stop: threading.Event) -> None:
    failures = 0
    while not stop.is_set():
        try:
            receiver.poll_once()
            failures = 0
        except Exception as exc:
            if isinstance(exc, TelegramError) and exc.code in _TOKEN_REFUSED:
                raise
            failures += 1
            _log_failure("receiving", exc)
            try:
                receiver.note_error(exc)
            except Exception as noted:
                _log_failure("recording the error", noted)
            stop.wait(_delay(exc, failures))


def _work(
    config: Config, api: TelegramAPI, wake: threading.Event, answering: threading.RLock, stop: threading.Event
) -> None:
    app = PIEApp(config)
    failures = 0
    try:
        worker = Worker(api, app, answering=answering)
        while not stop.is_set():
            try:
                busy = worker.step()
                failures = 0
            except Exception as exc:
                failures += 1
                _log_failure("answering", exc)
                stop.wait(_delay(exc, failures))
                continue
            if not busy:
                wake.wait(_IDLE_SECONDS)
                wake.clear()
    finally:
        app.close()


def _delay(exc: Exception, failures: int) -> float:
    asked = exc.retry_after if isinstance(exc, TelegramError) else None
    return float(asked) if asked else min(_MAX_WAIT, 2.0 ** min(failures, 6))


def _log_failure(what: str, exc: Exception) -> None:
    # Only TelegramError has a message known to be free of the token and of the user's text.
    logger.warning("%s failed: %s", what, exc if isinstance(exc, TelegramError) else type(exc).__name__)


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="pie-bot %(levelname)s %(message)s")
    apply_private_umask()
    load_environment()
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    try:
        settings = BotSettings.from_env()
        run_bot(Config(), TelegramAPI(settings.token), settings.allowed_user_id, stop)
    except (ValueError, TelegramError) as exc:
        print(f"pie-bot: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
