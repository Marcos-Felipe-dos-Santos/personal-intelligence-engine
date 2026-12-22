"""Local OpenAI-compatible backend (llama.cpp server), against a fake server on localhost."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.main import PIEApp, check_extractor_backend

pytestmark = pytest.mark.xfail(strict=True, reason="there is no local OpenAI-compatible backend")

ANSWER = {"types": ["log"], "areas": ["saude"], "project": None, "summary": "Dormiu mal", "tags": [], "confidence": 0.8}


@pytest.fixture
def server():
    """A chat completions server that records what it receives."""

    class Handler(BaseHTTPRequestHandler):
        requests = []
        status = 200
        content = json.dumps(ANSWER)

        def _send(self, body):
            data = json.dumps(body).encode("utf-8")
            self.send_response(type(self).status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send({"data": [{"id": "modelo-pequeno"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            type(self).requests.append((self.path, body))
            self._send({"model": "modelo-pequeno", "choices": [{"message": {"content": type(self).content}}]})

        def log_message(self, *args):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{http.server_port}"
    yield Handler
    http.shutdown()
    http.server_close()


@pytest.fixture
def make_app(tmp_path, server):
    apps = []

    def make(backend="local", url=None):
        app = PIEApp(Config(pie_home=tmp_path / "home", extractor_backend=backend, local_base_url=url or server.url))
        apps.append(app)
        return app

    yield make
    for app in apps:
        app.close()


def test_local_answer_becomes_an_entry(make_app, server):
    app = make_app()

    created = app.add_entry("dormi mal")

    assert (created["types"], created["areas"]) == (["log"], ["saude"])
    path, body = server.requests[0]
    assert path == "/v1/chat/completions"
    assert body["messages"][-1] == {"role": "user", "content": "dormi mal"}
    schema = body["response_format"]["json_schema"]["schema"]
    assert "saude" in schema["properties"]["areas"]["items"]["enum"]
    log = app.db.fetchone("SELECT method, model_name FROM audit_logs WHERE action = 'extraction_completed';")
    assert tuple(log) == ("local", "modelo-pequeno")


def test_private_entries_use_the_local_model(make_app, server, tmp_path):
    app = PIEApp(
        Config(
            pie_home=tmp_path / "other",
            extractor_backend="claude,local",
            claude_command=["nao-deve-ser-chamado"],
            local_base_url=server.url,
        )
    )
    try:
        created = app.add_entry("privado: dormi mal")
    finally:
        app.close()
    assert created["areas"] == ["saude"]
    assert len(server.requests) == 1


def test_only_this_machine_is_allowed(make_app):
    for url in ("http://192.168.0.10:8080", "https://api.example.com", "ftp://127.0.0.1"):
        with pytest.raises(ValueError, match="PIE_LOCAL_BASE_URL"):
            make_app(url=url)


@pytest.mark.parametrize("content", ["não é json", "[]", '{"types": []}'])
def test_bad_answers_are_errors(make_app, server, content):
    server.content = content
    with pytest.raises(ValueError, match="local model"):
        make_app().add_entry("nota")


def test_server_errors_and_absence_are_errors(make_app, server):
    server.status = 500
    with pytest.raises(ValueError, match="500"):
        make_app().add_entry("nota")
    with pytest.raises(ValueError, match="not reachable"):
        make_app(url="http://127.0.0.1:9").add_entry("nota")


@pytest.mark.parametrize("backend", ["local", "ollama"])
def test_a_system_proxy_never_sees_local_requests(make_app, server, monkeypatch, tmp_path, backend):
    """urllib would send even http://127.0.0.1 through HTTP_PROXY."""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    if backend == "local":
        assert make_app().add_entry("dormi mal")["areas"] == ["saude"]
    else:
        from personal_intelligence_engine.app.adapters.local_llm_extractor import UrllibOllamaClient

        UrllibOllamaClient().generate(base_url=server.url, model="m", prompt="p", timeout_seconds=5)
        assert server.requests[0][0] == "/api/generate"


def test_doctor_checks_the_local_server(tmp_path, server):
    up = check_extractor_backend(Config(pie_home=tmp_path, extractor_backend="local", local_base_url=server.url))
    assert up["ok"]
    assert "modelo-pequeno" in up["message"]
    down = check_extractor_backend(
        Config(pie_home=tmp_path, extractor_backend="local", local_base_url="http://127.0.0.1:9")
    )
    assert not down["ok"]
