"""Claude Haiku backend and extractor chain, with a fake `claude` command: no network, no account."""

import json
import sys

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp

FAKE_CLAUDE = '''
import json, os, sys
from pathlib import Path
here = Path(__file__).parent
text = sys.stdin.buffer.read().decode("utf-8")
prompt = Path(sys.argv[sys.argv.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
(here / "call.json").write_text(json.dumps(
    {"argv": sys.argv[1:], "prompt": prompt, "stdin": text, "env": dict(os.environ), "cwd": os.getcwd(), "files": os.listdir()}
), encoding="utf-8")
sys.stdout.buffer.write((here / "answer.json").read_bytes())
sys.exit(int((here / "exit.txt").read_text()))
'''


@pytest.fixture
def claude(tmp_path):
    """A stand-in for the claude command; `answer` sets what it prints."""

    class Fake:
        folder = tmp_path / "fake"
        command = [sys.executable, str(folder / "claude.py")]

        def answer(self, exit_code=0, envelope=None, **fields):
            answer = {"types": ["log"], "areas": [], "project": None, "summary": "Resumo", "tags": [], "confidence": 0.9}
            answer.update(fields)
            body = envelope or {"is_error": False, "structured_output": answer, "modelUsage": {"claude-haiku-5-5": {}}}
            (self.folder / "answer.json").write_text(json.dumps(body), encoding="utf-8")
            (self.folder / "exit.txt").write_text(str(exit_code))

        @property
        def call(self):
            path = self.folder / "call.json"
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    fake = Fake()
    fake.folder.mkdir()
    (fake.folder / "claude.py").write_text(FAKE_CLAUDE, encoding="utf-8")
    fake.answer()
    return fake


@pytest.fixture
def make_app(tmp_path, claude):
    apps = []

    def make(backend="claude"):
        app = PIEApp(Config(pie_home=tmp_path / "home", extractor_backend=backend, claude_command=claude.command))
        apps.append(app)
        return app

    yield make
    for app in apps:
        app.close()


def test_the_default_backend_never_calls_claude(tmp_path, monkeypatch):
    monkeypatch.delenv("PIE_EXTRACTOR_BACKEND", raising=False)
    assert Config(pie_home=tmp_path).extractor_backends == ["fake"]


def test_answer_becomes_a_categorized_entry(make_app, claude):
    app = make_app()
    app.add_entry("Entrada antiga", project="Horta")
    claude.answer(types=["decision", "candidate_task"], areas=["casa"], project="Horta", summary="Trocar o filtro", tags=["Água"])

    created = app.add_entry("Decidi trocar o filtro, falta comprar")

    assert created["types"] == ["decision", "candidate_task"]
    assert (created["areas"], created["project"]) == (["casa"], "Horta")
    assert created["validation_status"] == "valid"
    log = app.db.fetchone(
        "SELECT method, model_name, prompt_version FROM audit_logs WHERE action = 'extraction_completed' "
        "AND raw_entry_id = ?;",
        (created["entry_id"],),
    )
    assert tuple(log) == ("claude", "claude-haiku-5-5", "categorize_v2")


def test_call_is_isolated(make_app, claude, monkeypatch):
    monkeypatch.setenv("PIE_TELEGRAM_BOT_TOKEN", "123:secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-value")
    app = make_app()
    app.add_entry("Comprei pão na padaria nova")

    call = claude.call
    assert call["stdin"] == "Comprei pão na padaria nova"
    assert not any("padaria" in arg for arg in call["argv"])  # visible to other users in the process list
    assert "PIE_TELEGRAM_BOT_TOKEN" not in call["env"]
    assert "ANTHROPIC_API_KEY" not in call["env"]
    assert call["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-value"
    assert call["files"] == []  # an empty folder: no CLAUDE.md, no project settings
    argv = call["argv"]
    assert argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv
    assert "--no-session-persistence" in argv
    assert argv[argv.index("--model") + 1] == "haiku"
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert "saude" in schema["properties"]["areas"]["items"]["enum"]


def test_failures_are_reported_without_the_text(make_app, claude):
    app = make_app()
    claude.answer(exit_code=1, envelope={"is_error": True, "result": "You've hit your limit. Texto muito pessoal"})

    with pytest.raises(ValueError, match="hit your limit"):
        app.add_entry("Texto muito pessoal")

    error = app.db.fetchone("SELECT error_message FROM audit_logs WHERE status = 'error';")["error_message"]
    assert "hit your limit" in error
    assert "pessoal" not in error


@pytest.mark.parametrize(
    "envelope", [{"is_error": False, "result": "texto solto"}, {"is_error": False, "structured_output": {"types": []}}]
)
def test_invalid_answers_are_errors(make_app, claude, envelope):
    claude.answer(envelope=envelope)
    with pytest.raises(ValueError, match="[Cc]laude"):
        make_app().add_entry("Nota")


def test_missing_command_is_a_clear_error(tmp_path):
    app = PIEApp(Config(pie_home=tmp_path, extractor_backend="claude", claude_command=["claude-que-nao-existe"]))
    try:
        with pytest.raises(ValueError, match="not found"):
            app.add_entry("Nota")
    finally:
        app.close()


def test_chain_falls_back_and_audits_who_answered(make_app, claude):
    claude.answer(exit_code=1, envelope={"is_error": True, "result": "limit"})
    app = make_app("claude,fake")

    created = app.add_entry("Decidi usar SQLite")

    assert created["entry_type"] == "decision"
    methods = [row["method"] for row in app.db.fetchall("SELECT method FROM audit_logs WHERE action = 'extraction_completed';")]
    assert methods == ["claude", "fake_extractor"]  # Claude failed, but it got the text


def test_unknown_backend_in_a_chain_is_refused(tmp_path):
    with pytest.raises(ValueError, match="backend 'gpt'"):
        PIEApp(Config(pie_home=tmp_path, extractor_backend="claude,gpt"))


@pytest.mark.parametrize(
    ("fields", "doubt"),
    [
        ({"areas": []}, "no_area"),
        ({"areas": ["casa"], "project": "Projeto Inédito"}, "new_project"),
        ({"areas": ["casa"], "confidence": 0.3}, "low_confidence"),
    ],
)
def test_doubts_send_the_entry_to_review(make_app, claude, fields, doubt):
    claude.answer(**fields)
    app = make_app()

    created = app.add_entry("Nota ambígua")

    assert created["validation_status"] == "needs_review"
    assert created["doubts"] == [doubt]


def test_what_the_user_chose_is_not_in_doubt(make_app, claude):
    claude.answer(areas=[], project="Projeto Inédito")

    created = make_app().add_entry("Nota", project="Horta", areas=["casa"])

    assert created["doubts"] == []
    assert created["validation_status"] == "valid"


def test_private_entries_never_reach_claude(make_app, claude):
    app = make_app()

    created = app.add_entry("Privado: consulta médica amanhã")

    assert claude.call is None
    assert created["validation_status"] == "needs_review"
    app.reprocess.reprocess_entry(created["structured_entry_id"], dry_run=False)
    captured = app.captures.capture("privado : outra coisa", channel="telegram", external_id="7:1")
    app.queue.process_next()
    assert claude.call is None
    # The original text is kept as it was sent.
    raw = app.db.fetchone("SELECT content FROM raw_entries WHERE id = ?;", (captured.raw_entry_id,))
    assert raw["content"] == "privado : outra coisa"


def test_private_projects_are_not_named_in_the_prompt(make_app, claude):
    app = make_app()
    app.add_entry("privado: x", project="Terapia")
    app.add_entry("y", project="Horta")
    app.add_entry("z")

    prompt = claude.call["prompt"]
    assert not any("Horta" in argument for argument in claude.call["argv"])
    assert "Horta" in prompt
    assert "Terapia" not in prompt


def test_private_entries_are_hidden_from_the_diary_mcp(make_app):
    from personal_intelligence_engine.mcp_server.tools import PIETools, ToolInputError

    app = make_app("fake")
    private = app.add_entry("privado: exame de sangue", project="rotina")
    app.add_entry("Exame de direção", project="rotina")
    tools = PIETools.open(app.config)

    assert len(tools.search_memory("exame")["entries"]) == 1
    assert len(tools.list_entries()["entries"]) == 1
    with pytest.raises(ToolInputError):
        tools.get_entry(private["structured_entry_id"])
    report = tools.report("project", project="rotina")
    assert private["structured_entry_id"] not in report["markdown"]
    assert "sangue" not in report["markdown"]
    assert "Private entries are not included" in report["markdown"]
    # The user's own commands still see everything.
    assert len(app.search_entries("exame")) == 2


def test_doctor_and_evaluation_accept_the_backend(monkeypatch, tmp_path, claude):
    from click.testing import CliRunner

    from personal_intelligence_engine.app.cli.commands import cli
    from personal_intelligence_engine.app.main import check_extractor_backend

    config = Config(pie_home=tmp_path / "home", extractor_backend="claude,fake", claude_command=claude.command)
    result = check_extractor_backend(config)
    assert result["ok"]
    assert "claude" in result["message"]
    missing = Config(pie_home=tmp_path / "home", extractor_backend="claude", claude_command=["nao-existe"])
    assert not check_extractor_backend(missing)["ok"]

    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    output = CliRunner().invoke(cli, ["evaluate", "extraction", "--cases", "messages"])
    assert output.exit_code == 0, output.output
    assert "types" in output.output
    assert "areas" in output.output


def test_message_fixture_is_well_formed():
    from personal_intelligence_engine.app.cli.commands import EVALUATION_CASES
    from personal_intelligence_engine.app.domain.types import EntryType

    cases = json.loads(EVALUATION_CASES["messages"].read_text(encoding="utf-8"))
    assert len(cases) >= 30
    assert len({case["id"] for case in cases}) == len(cases)
    known = {member.value for member in EntryType}
    areas = {"saude", "trabalho", "estudos", "financas", "pessoas", "casa", "lazer", "projetos"}
    for case in cases:
        assert set(case["expected"]["types"]) <= known
        assert set(case["expected"]["areas"]) <= areas
    assert sum(len(case["expected"]["types"]) > 1 for case in cases) >= 6
    assert sum(len(case["expected"]["areas"]) > 1 for case in cases) >= 5
