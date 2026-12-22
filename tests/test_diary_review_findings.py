"""Defects found when reviewing the Telegram diary as a whole."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp
from tests.fake_telegram import ME, FakeTelegram


@pytest.fixture
def app(tmp_path):
    application = PIEApp(Config(pie_home=tmp_path / "home", extractor_backend="fake"))
    yield application
    application.close()


def _bot(app, telegram):
    from personal_intelligence_engine.telegram_bot.receiver import Receiver
    from personal_intelligence_engine.telegram_bot.worker import Worker

    return Receiver(telegram, app, allowed_user_id=ME), Worker(telegram, app)


@pytest.mark.xfail(strict=True, reason="diary files synced to another folder are indexed")
def test_diary_files_are_never_indexed_wherever_they_are(app, tmp_path):
    """A synced copy of the notes would put the diary in the always-open second brain."""
    from personal_intelligence_engine.index.database import open_index_database
    from personal_intelligence_engine.index.ingest import ingest_folder

    created = app.add_entry("Decidi mudar de casa", project="mudanca", types=["decision", "candidate_task"])
    today = app.get_entry_detail(created["structured_entry_id"])["created_at"][:10]
    generated = [
        created["note_path"],
        app.generate_daily_report(today)["file_path"],
        app.generate_weekly_report(today)["file_path"],
        app.generate_project_report("mudanca")["file_path"],
        app.generate_decisions_report()["file_path"],
        app.generate_tasks_report()["file_path"],
        app.backup_export.export_markdown(),
    ]
    synced = tmp_path / "synced" / "pie"
    synced.mkdir(parents=True)
    for i, path in enumerate(generated):
        (synced / f"{i}.md").write_bytes(Path(path).read_bytes())
    (synced / "README.md").write_text("# Projeto\n\nComo instalar.\n", encoding="utf-8")
    db = open_index_database(tmp_path / "index.db")
    db.run_migrations()
    try:
        ingest_folder(db, tmp_path / "synced", source_name="projetos", stability_seconds=0)
        rows = db.fetchall("SELECT DISTINCT d.rel_path FROM documents d JOIN chunks c ON c.document_id = d.id;")
        assert [row["rel_path"] for row in rows] == ["pie/README.md"]
    finally:
        db.close()


@pytest.mark.xfail(strict=True, reason="message ids of a new bot collide with the old one's")
def test_a_new_bot_does_not_lose_messages(app):
    old, new = FakeTelegram(), FakeTelegram()
    old.bot_id, new.bot_id = "1", "2"
    old.message("do bot antigo", message_id=5)
    new.message("do bot novo", message_id=5)
    for telegram in (old, new):
        _bot(app, telegram)[0].poll_once()

    assert app.db.fetchone("SELECT COUNT(*) AS n FROM raw_entries;")["n"] == 2


@pytest.mark.xfail(strict=True, reason="an archived area makes the save button fail")
def test_areas_can_be_corrected_when_one_was_archived(app):
    telegram = FakeTelegram()
    receiver, worker = _bot(app, telegram)
    app.add_entry("Nota", areas=["lazer"])
    raw = app.db.fetchone("SELECT id FROM raw_entries;")["id"]
    app.areas.archive("lazer")
    message = {"message_id": telegram.send_message(ME, "x"), "chat_id": ME}
    telegram.tap_data(f"a:{raw}", message=message)
    receiver.poll_once()
    telegram.tap("Casa")
    receiver.poll_once()
    telegram.tap("Pronto")
    receiver.poll_once()

    assert app.entry_for_raw(raw)["areas"] == ["lazer", "casa"]


@pytest.mark.xfail(strict=True, reason="a refused correction stops the receiver")
def test_a_refused_correction_is_a_notice_not_a_failure(app, monkeypatch):
    telegram = FakeTelegram()
    receiver, worker = _bot(app, telegram)
    telegram.message("Nota")
    receiver.poll_once()
    worker.step()

    def refuse(*args, **kwargs):
        raise ValueError("not possible")

    monkeypatch.setattr(app, "delete_entry", refuse)
    telegram.tap("Apagar")
    receiver.poll_once()

    assert "Não consegui" in telegram.answers[-1]["text"]


@pytest.mark.xfail(strict=True, reason="the answer can overtake the 'saved' message")
def test_result_never_overtakes_the_saved_message(app):
    """The worker finishes while the receiver is still sending "saved"."""
    telegram = FakeTelegram()
    lock = threading.RLock()
    from personal_intelligence_engine.telegram_bot.receiver import Receiver
    from personal_intelligence_engine.telegram_bot.worker import Worker

    receiver = Receiver(telegram, app, allowed_user_id=ME, answering=lock)
    finished = threading.Event()

    def work():
        own = PIEApp(app.config)
        Worker(telegram, own, answering=lock).step()
        own.close()
        finished.set()

    real_send = telegram.send_message
    thread = threading.Thread(target=work)

    def slow_send(*args, **kwargs):
        if not thread.ident:
            thread.start()
            finished.wait(0.5)
        return real_send(*args, **kwargs)

    telegram.send_message = slow_send
    telegram.message("Decidi usar SQLite")
    receiver.poll_once()
    thread.join(timeout=10)

    assert len(telegram.sent) == 1
    assert "Guardei" in telegram.last["text"]


@pytest.mark.xfail(strict=True, reason="only 'privado:' with a colon at the very start counts")
@pytest.mark.parametrize("text", ["privado consulta", "🔒 privado: x", "\"Privado\" - x", "PRIVADO\nx", "*privado* x"])
def test_forgetting_the_colon_still_keeps_it_private(text):
    from personal_intelligence_engine.app.services.curation import is_private_text

    assert is_private_text(text)


def test_ordinary_texts_are_not_private():
    from personal_intelligence_engine.app.services.curation import is_private_text

    for text in ("privada do banheiro entupiu", "privadoria", "li sobre o setor privado: caro", "nota"):
        assert not is_private_text(text), text


@pytest.mark.xfail(strict=True, reason="chat deletions are audited as made in the CLI")
def test_chat_deletions_are_audited_as_such(app):
    telegram = FakeTelegram()
    receiver, worker = _bot(app, telegram)
    telegram.message("Nota")
    receiver.poll_once()
    worker.step()
    for label in ("Apagar", "Desfazer"):
        telegram.tap(label)
        receiver.poll_once()

    rows = app.db.fetchall("SELECT method FROM audit_logs WHERE action IN ('entry_deleted', 'entry_restored');")
    assert [row["method"] for row in rows] == ["telegram", "telegram"]


def test_api_speaks_the_bot_protocol(monkeypatch):
    """The real client against a local HTTP server that answers like Telegram."""
    from personal_intelligence_engine.telegram_bot import api as api_module

    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = self.path.rsplit("/", 1)[1]
            calls.append((self.path, body))
            status, answer = 200, {"ok": True, "result": True}
            if method == "sendMessage":
                answer["result"] = {"message_id": 42}
            elif method == "getUpdates":
                answer["result"] = [{"update_id": 9}]
            elif method == "editMessageText":
                status, answer = 400, {"ok": False, "error_code": 400, "description": body["text"]}
            elif method == "answerCallbackQuery":
                status = 429
                answer = {"ok": False, "error_code": 429, "description": "wait", "parameters": {"retry_after": 3}}
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    monkeypatch.setattr(api_module, "_API", f"http://127.0.0.1:{http.server_port}")
    api = api_module.TelegramAPI("1:abc")
    keyboard = [[{"text": "Tipo", "callback_data": "t:x"}]]
    try:
        assert api.get_updates(8, 0) == [{"update_id": 9}]
        assert api.send_message(7, "é <b>texto</b>", reply_to=5, keyboard=keyboard) == 42
        api.edit_message(7, 42, "Bad Request: message is not modified")  # not an error
        with pytest.raises(api_module.TelegramError) as gone:
            api.edit_message(7, 42, "Bad Request: message to edit not found")
        with pytest.raises(api_module.TelegramError) as limited:
            api.answer_callback("cb")
    finally:
        http.shutdown()
        http.server_close()

    assert gone.value.code == 400
    assert limited.value.retry_after == 3
    path, updates = calls[0]
    assert path == "/bot1:abc/getUpdates"
    assert (updates["offset"], updates["allowed_updates"]) == (8, ["message", "edited_message", "callback_query"])
    _, sent = calls[1]
    assert sent["reply_parameters"] == {"message_id": 5, "allow_sending_without_reply": True}
    assert sent["reply_markup"] == {"inline_keyboard": keyboard}
    assert sent["text"] == "é <b>texto</b>"
    assert "parse_mode" not in sent


@pytest.mark.xfail(strict=True, reason="the guide syncs the diary notes of the project folder")
def test_guide_keeps_the_diary_out_of_the_project_sync():
    guide = (Path(__file__).resolve().parents[1] / "docs" / "deploy-homelab.md").read_text(encoding="utf-8")
    block = guide[guide.index("    .git\n") : guide.index("    !*.md\n")]
    for folder in ("notes", "reports", "exports", "backups"):
        assert f"    {folder}\n" in block, folder
