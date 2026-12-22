"""Correcting, deleting and looking up entries from the chat."""

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp
from tests.fake_telegram import ME, STRANGER, FakeTelegram

pytestmark = pytest.mark.xfail(strict=True, reason="the bot has no buttons nor lookups")


class Stub:
    def __init__(self, **answer):
        self.answer = answer

    def extract(self, content):
        from personal_intelligence_engine.app.domain.schemas import ExtractionResult

        return ExtractionResult(**{"entry_type": "log", "summary": content, "confidence": 0.9, **self.answer})


class Chat:
    """A person talking to the bot: every action is handled right away."""

    def __init__(self, app):
        from personal_intelligence_engine.telegram_bot.receiver import Receiver
        from personal_intelligence_engine.telegram_bot.worker import Worker

        self.app = app
        self.telegram = FakeTelegram()
        self._receiver = Receiver(self.telegram, app, allowed_user_id=ME)
        self._worker = Worker(self.telegram, app)

    def _run(self):
        self._receiver.poll_once()
        while self._worker.step():
            pass

    def say(self, text, **extra):
        self.telegram.message(text, **extra)
        self._run()
        return self.last

    def tap(self, label, **extra):
        self.telegram.tap(label, **extra)
        self._run()
        return self.last

    @property
    def last(self):
        return self.telegram.last

    @property
    def buttons(self):
        return [button["text"] for row in self.last["keyboard"] or [] for button in row]


@pytest.fixture
def app(tmp_path):
    application = PIEApp(Config(pie_home=tmp_path / "home", extractor_backend="fake"))
    application.extraction._extractor = Stub(areas=["casa"])
    yield application
    application.close()


@pytest.fixture
def chat(app):
    return Chat(app)


def _entry(app):
    raw = app.db.fetchone("SELECT id FROM raw_entries ORDER BY rowid DESC;")["id"]
    return app.entry_for_raw(raw)


def test_types_are_toggled_and_saved_as_one_revision(app, chat):
    chat.say("Trocar a lâmpada")
    chat.tap("Tipo")
    assert "✓ Registro" in chat.buttons

    chat.tap("Tarefa")
    chat.tap("Registro")
    assert "✓ Tarefa" in chat.buttons
    assert "✓ Registro" not in chat.buttons
    chat.tap("Pronto")

    assert _entry(app)["types"] == ["candidate_task"]
    assert "Tarefa" in chat.last["text"]
    revisions = app.db.fetchall("SELECT actor FROM structured_entry_revisions;")
    assert [row["actor"] for row in revisions] == ["user"]


def test_several_areas_and_limits(app, chat):
    chat.say("Nota")
    chat.tap("Área")
    chat.tap("Saúde")
    chat.tap("Lazer")
    chat.tap("Estudos")  # a fourth one
    assert "3" in chat.telegram.answers[-1]["text"]
    chat.tap("Pronto")
    assert _entry(app)["areas"] == ["casa", "saude", "lazer"]

    chat.tap("Área")
    for area in ("Casa", "Saúde", "Lazer"):
        chat.tap(area)
    chat.tap("Pronto")
    assert _entry(app)["areas"] == []

    chat.tap("Tipo")
    chat.tap("Registro")
    chat.tap("Pronto")  # an entry needs a type
    assert "pelo menos um" in chat.telegram.answers[-1]["text"]
    chat.tap("Voltar")
    assert _entry(app)["types"] == ["log"]


def test_correction_survives_reprocessing(app, chat):
    chat.say("Nota")
    chat.tap("Área")
    chat.tap("Casa")
    chat.tap("Trabalho")
    chat.tap("Pronto")

    app.extraction._extractor = Stub(areas=["lazer"], types=["idea"])
    app.reprocess.reprocess_entry(_entry(app)["structured_entry_id"], dry_run=False)

    assert _entry(app)["areas"] == ["trabalho"]


def test_known_new_and_no_project(app, chat):
    app.add_entry("x", project="Horta")
    chat.say("Comprar terra")
    chat.tap("Projeto")
    chat.tap("Horta")
    assert _entry(app)["project"] == "Horta"

    chat.tap("Projeto")
    chat.tap("Outro")
    prompt = chat.last
    chat.say("Site da feira", reply_to_message={"message_id": prompt["message_id"], "text": prompt["text"]})
    assert _entry(app)["project"] == "Site da feira"
    # The project name was an answer, not a new diary entry.
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM raw_entries;")["n"] == 2
    assert "Site da feira" in chat.last["text"]

    chat.tap("Projeto")
    chat.tap("Sem projeto")
    assert _entry(app)["project"] is None


def test_delete_and_undo(app, chat):
    chat.say("Apagar isto")
    entry_id = _entry(app)["structured_entry_id"]

    chat.tap("Apagar")
    assert app.list_entries() == []
    assert chat.buttons == ["Desfazer"]
    chat.tap("Desfazer")

    assert [e["structured_entry_id"] for e in app.list_entries()] == [entry_id]
    assert "Guardei" in chat.last["text"]


def test_doubt_is_confirmed_with_one_tap(app, chat):
    app.extraction._extractor = Stub(extra={"doubts": ["no_area"]})
    chat.say("Nota")
    assert _entry(app)["validation_status"] == "needs_review"

    chat.tap("Está certo")

    assert _entry(app)["validation_status"] == "valid"
    assert "dúvida" not in chat.last["text"]
    assert not any("certo" in label for label in chat.buttons)


def test_correcting_settles_the_doubt(app, chat):
    app.extraction._extractor = Stub(extra={"doubts": ["no_area"]})
    chat.say("Nota")
    chat.tap("Área")
    chat.tap("Casa")
    chat.tap("Pronto")

    assert _entry(app)["validation_status"] == "valid"
    assert "dúvida" not in chat.last["text"]


def test_strangers_cannot_press_buttons(app, chat):
    chat.say("Nota")
    chat.tap("Apagar", sender=STRANGER)

    assert len(app.list_entries()) == 1
    assert chat.telegram.answers == []


@pytest.mark.parametrize("data", ["", "d", "d:nao-existe", "T:x:y", "zz:1:2:3", "d:' OR 1=1"])
def test_old_or_broken_buttons_do_nothing(app, chat, data):
    chat.say("Nota")
    chat.telegram.tap_data(data)
    chat._run()

    assert len(app.list_entries()) == 1
    assert len(chat.telegram.answers) == 1


def test_button_data_fits_the_telegram_limit(app, chat):
    app.areas.add("Uma área com nome bem comprido")
    chat.say("Nota")
    for opener in ("Tipo", "Área", "Projeto"):
        chat.tap(opener)
        for row in chat.last["keyboard"]:
            assert all(len(button["callback_data"].encode()) <= 64 for button in row)
        chat.tap("Voltar")


def test_lookups_hide_private_entries(app, chat):
    chat.say("Reguei as plantas")
    chat.say("privado: consulta das plantas medicinais")

    today = chat.say("/hoje")["text"]
    assert "Reguei as plantas" in today
    assert "medicinais" not in today
    assert "1 privada" in today

    found = chat.say("/buscar plantas")["text"]
    assert "Reguei" in found
    assert "medicinais" not in found
    assert "Escreva" in chat.say("/buscar")["text"]
    assert "Nada" in chat.say("/buscar abacaxi")["text"]
    # Commands are not diary entries.
    assert app.db.fetchone("SELECT COUNT(*) AS n FROM raw_entries;")["n"] == 2


def test_pending_entries_can_be_confirmed(app, chat):
    app.extraction._extractor = Stub(confidence=0.4)
    app.add_entry("Entrada antiga da CLI")

    chat.say("/pendentes")
    assert "Entrada antiga da CLI" in chat.last["text"]
    chat.tap("Está certo")

    assert app.list_review_entries() == []
    assert "Nada" in chat.say("/pendentes")["text"]
    assert "/buscar" in chat.say("/ajuda")["text"]
