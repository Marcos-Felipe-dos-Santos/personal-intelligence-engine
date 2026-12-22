"""Categorize entries with a model on this machine, through an OpenAI-compatible server.

Made for `llama-server` (llama.cpp); Ollama also answers at /v1. Only local
addresses are accepted, with no override: private entries rely on it.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from personal_intelligence_engine.app.adapters.categorizer import (
    PROMPT_VERSION,
    ContextProvider,
    answer_schema,
    build_prompt,
    parse_answer,
)
from personal_intelligence_engine.app.adapters.loopback import is_cloud_model, is_local_url, open_url
from personal_intelligence_engine.app.domain.errors import ExtractorError
from personal_intelligence_engine.app.domain.schemas import ExtractionResult, Provenance

_MAX_ANSWER_TOKENS = 600


class LocalExtractor:
    """Extractor backed by /v1/chat/completions on localhost."""

    method = "local"
    remote = False
    prompt_version = PROMPT_VERSION

    def __init__(self, *, base_url: str, model: str, timeout_seconds: float, context: ContextProvider) -> None:
        url = base_url.strip().rstrip("/")
        if urllib.parse.urlparse(url).scheme not in {"http", "https"} or not is_local_url(url):
            raise ValueError("PIE_LOCAL_BASE_URL must be an http(s) address of this machine, such as http://127.0.0.1:8080.")
        if is_cloud_model(model):
            raise ValueError("PIE_LOCAL_MODEL is a cloud model: it would not run on this machine.")
        self._base_url = url
        self.model_name = model or None  # a single-model server ignores the name
        self._timeout_seconds = timeout_seconds
        self._context = context

    def extract(self, content: str) -> ExtractionResult:
        context = self._context()
        body = self._request(
            "/v1/chat/completions",
            {
                "model": self.model_name or "local",
                "messages": [
                    {"role": "system", "content": build_prompt(context)},
                    {"role": "user", "content": content},
                ],
                "temperature": 0,
                "max_tokens": _MAX_ANSWER_TOKENS,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "entry", "strict": True, "schema": answer_schema(context)},
                },
                # Small reasoning models would spend the whole answer thinking.
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )
        try:
            answer = json.loads(body["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ExtractorError("The local model did not answer with the expected JSON.") from exc
        served = body.get("model")
        provenance = Provenance(
            method=self.method,
            model_name=served if isinstance(served, str) and served else self.model_name,
            prompt_version=self.prompt_version,
        )
        return parse_answer(answer, context, provenance, backend="The local model")

    def health_check(self) -> tuple[bool, str]:
        try:
            body = self._request("/v1/models")
        except ExtractorError as exc:
            return False, str(exc)
        names = [str(item.get("id")) for item in body.get("data") or [] if isinstance(item, dict)]
        return True, f"local model server at {self._base_url} ({', '.join(names) or 'no model listed'})."

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{self._base_url}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with open_url(request, self._timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            raise ExtractorError(f"The local model server answered HTTP {exc.code}.") from exc
        except TimeoutError as exc:
            raise ExtractorError(f"The local model did not answer in {self._timeout_seconds:g} s.") from exc
        except OSError as exc:  # URLError is an OSError
            raise ExtractorError(f"The local model server is not reachable at {self._base_url}.") from exc
        except json.JSONDecodeError as exc:
            raise ExtractorError("The local model server did not answer with JSON.") from exc
        if not isinstance(body, dict):
            raise ExtractorError("The local model server gave an unexpected answer.")
        return body
