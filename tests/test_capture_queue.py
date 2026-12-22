"""Capture saves the text first; a durable queue categorizes it later, once, even after crashes."""

import threading
from datetime import UTC, datetime, timedelta

import pytest
from click.testing import CliRunner

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp

pytestmark = pytest.mark.xfail(strict=True, reason="there is no capture queue")

START = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def config(tmp_path):
    return Config(pie_home=tmp_path / "home", extractor_backend="fake")


@pytest.fixture
def app(config):
    application = PIEApp(config)
    yield application
    application.close()


class Flaky:
    """Extractor that fails a number of times before answering."""

    def __init__(self, failures):
        self.failures = failures
        self.calls = 0

    def extract(self, content):
        from personal_intelligence_engine.app.domain.schemas import ExtractionResult

        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("limit reached")
        return ExtractionResult(entry_type="log", summary=content, confidence=0.9)


def _count(app, table):
    return app.db.fetchone(f"SELECT COUNT(*) AS n FROM {table};")["n"]


def _state(app, raw_entry_id):
    return dict(app.db.fetchone("SELECT * FROM captures WHERE raw_entry_id = ?;", (raw_entry_id,)))


def test_capture_saves_without_categorizing(app):
    app.extraction._extractor = Flaky(99)

    captured = app.captures.capture("Dormi mal hoje", channel="telegram", external_id="7:1", reply={"chat_id": 7})

    assert captured.created
    raw = app.db.fetchone("SELECT content, source, status FROM raw_entries;")
    assert tuple(raw) == ("Dormi mal hoje", "telegram", "pending")
    assert app.extraction._extractor.calls == 0
    assert _count(app, "structured_entries") == 0
    assert _count(app, "audit_logs") == 1


def test_same_message_twice_creates_one_entry(app):
    first = app.captures.capture("Oi", channel="telegram", external_id="7:1")
    again = app.captures.capture("Oi", channel="telegram", external_id="7:1")
    other = app.captures.capture("Oi", channel="telegram", external_id="7:2")

    assert not again.created
    assert again.raw_entry_id == first.raw_entry_id
    assert other.created
    assert _count(app, "raw_entries") == 2


def test_worker_categorizes_and_finishes(app):
    captured = app.captures.capture("Decidi usar SQLite", channel="telegram", external_id="7:1", reply={"chat_id": 7})

    done = app.queue.process_next(now=START + timedelta(days=400))

    assert done.state == "done"
    assert done.raw_entry_id == captured.raw_entry_id
    assert done.entry["entry_type"] == "decision"
    assert done.reply == {"chat_id": 7}
    assert app.queue.process_next(now=START + timedelta(days=400)) is None


def test_failures_wait_longer_each_time_and_do_not_flood_the_audit(app):
    app.extraction._extractor = Flaky(3)
    captured = app.captures.capture("Nota", channel="telegram", external_id="7:1", now=START)
    logs = _count(app, "audit_logs")

    now, waits = START, []
    for _ in range(3):
        failed = app.queue.process_next(now=now)
        assert failed.state == "queued"
        assert app.queue.process_next(now=now) is None  # not due yet
        due = datetime.fromisoformat(_state(app, captured.raw_entry_id)["next_attempt_at"])
        waits.append(due - now)
        now = due

    assert waits == sorted(waits)
    assert waits[0] == timedelta(minutes=1)
    assert waits[-1] > waits[0]
    assert _count(app, "audit_logs") == logs
    assert "limit reached" in _state(app, captured.raw_entry_id)["last_error"]
    assert app.queue.process_next(now=now).state == "done"


def test_gives_up_after_the_last_attempt_and_stays_recoverable(app):
    from personal_intelligence_engine.app.services.queue_service import MAX_ATTEMPTS

    app.extraction._extractor = Flaky(MAX_ATTEMPTS)
    captured = app.captures.capture("Nota", channel="telegram", external_id="7:1", now=START)
    now = START
    for _ in range(MAX_ATTEMPTS):
        now += timedelta(hours=7)
        last = app.queue.process_next(now=now)

    assert last.state == "failed"
    assert app.queue.process_next(now=now + timedelta(days=9)) is None
    errors = app.db.fetchone("SELECT COUNT(*) AS n FROM audit_logs WHERE status = 'error';")["n"]
    assert errors == 1

    app.retry_raw_entry(captured.raw_entry_id)
    assert _state(app, captured.raw_entry_id)["state"] == "done"


def test_crash_while_working_is_picked_up_after_the_lease(app):
    captured = app.captures.capture("Nota", channel="telegram", external_id="7:1", now=START)
    assert app.queue.claim_next(now=START) is not None  # the process dies here

    assert app.queue.process_next(now=START + timedelta(minutes=1)) is None
    done = app.queue.process_next(now=START + timedelta(hours=1))

    assert (done.raw_entry_id, done.state) == (captured.raw_entry_id, "done")
    assert _count(app, "structured_entries") == 1


def test_crash_after_saving_does_not_categorize_again(app):
    app.captures.capture("Nota", channel="telegram", external_id="7:1", now=START)
    app.queue.process_next(now=START)
    app.db.execute("UPDATE captures SET state = 'working', lease_until = ?;", (START.isoformat(),))
    app.db.commit()

    again = app.queue.process_next(now=START + timedelta(hours=1))

    assert again.state == "done"
    assert again.entry is not None
    assert _count(app, "structured_entries") == 1


def test_two_workers_never_take_the_same_item(config, app):
    for i in range(12):
        app.captures.capture(f"Nota {i}", channel="telegram", external_id=f"7:{i}")
    later = datetime.now(UTC) + timedelta(minutes=1)
    seen, errors = [], []

    def work():
        worker = PIEApp(config)
        try:
            while (item := worker.queue.process_next(now=later)) is not None:
                seen.append(item.raw_entry_id)
        except Exception as exc:
            errors.append(exc)
        finally:
            worker.close()

    threads = [threading.Thread(target=work) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(seen) == len(set(seen)) == 12
    assert _count(app, "structured_entries") == 12


def test_a_late_worker_cannot_save_a_second_time(app):
    """The lease expired while the AI was answering and someone else finished the item."""
    captured = app.captures.capture("Nota", channel="telegram", external_id="7:1", now=START)
    other = Flaky(0)

    class Slow:
        def extract(self, content):
            app.extraction._extractor = other
            app.queue.process_next(now=START + timedelta(hours=1))
            return other.extract(content)

    app.extraction._extractor = Slow()
    app.queue.process_next(now=START)

    assert _count(app, "structured_entries") == 1
    assert _state(app, captured.raw_entry_id)["state"] == "done"


def test_retry_respects_a_live_lease(app):
    captured = app.captures.capture("Nota", channel="telegram", external_id="7:1")
    now = datetime.now(UTC)
    app.queue.claim_next(now=now)

    with pytest.raises(ValueError, match="being processed"):
        app.retry_raw_entry(captured.raw_entry_id)


def test_purge_removes_the_queue_row(app):
    app.captures.capture("Nota", channel="telegram", external_id="7:1", now=START)
    done = app.queue.process_next(now=START)
    app.delete_entry(done.entry["structured_entry_id"])

    app.purge_deleted("2999-01-01")

    assert _count(app, "raw_entries") == 0
    assert _count(app, "captures") == 0


def test_cli_queue_status_and_run(monkeypatch, tmp_path):
    from personal_intelligence_engine.app.cli.commands import cli

    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PIE_EXTRACTOR_BACKEND", "fake")
    app = PIEApp()
    app.captures.capture("Decidi usar SQLite", channel="telegram", external_id="7:1")
    app.captures.capture("Outra nota", channel="telegram", external_id="7:2")
    app.close()
    runner = CliRunner()

    before = runner.invoke(cli, ["queue", "status"])
    assert before.exit_code == 0, before.output
    assert "Waiting: 2" in before.output
    assert "SQLite" not in before.output

    one = runner.invoke(cli, ["queue", "run", "--once"])
    assert "Categorized: 1" in one.output
    rest = runner.invoke(cli, ["queue", "run"])
    assert "Categorized: 1" in rest.output
    assert "Waiting: 0" in runner.invoke(cli, ["queue", "status"]).output
