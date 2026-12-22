"""Categorize entries with Claude, through the `claude` command and the user's own subscription.

Each entry is one `claude -p` call with no tools, no MCP servers, no settings
and no saved session, in an empty folder. The text goes through
stdin and the prompt, which names projects, through a file only this user can
read, because arguments are visible to other users in the process list. The
answer schema is still an argument: it lists the ids of the areas.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from personal_intelligence_engine.app.adapters.categorizer import (
    PROMPT_VERSION,
    ContextProvider,
    answer_schema,
    build_prompt,
    parse_answer,
)
from personal_intelligence_engine.app.domain.errors import ExtractorError
from personal_intelligence_engine.app.domain.schemas import ExtractionResult, Provenance

# Everything the command needs to run and to find its login. Nothing else is
# passed: not the bot token, and not ANTHROPIC_API_KEY, which would bill the API.
_ENV_ALLOWED = (
    "PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "XDG_CONFIG_HOME",
    "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP",
    "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
    "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN",
)  # fmt: skip


class ClaudeExtractor:
    """Extractor backed by `claude -p`."""

    method = "claude"
    remote = True
    prompt_version = PROMPT_VERSION

    def __init__(self, *, command: list[str], model: str, timeout_seconds: float, context: ContextProvider) -> None:
        self._command = command
        self.model_name = model
        self._timeout_seconds = timeout_seconds
        self._context = context

    def extract(self, content: str) -> ExtractionResult:
        context = self._context()
        envelope = self._run(content, build_prompt(context), json.dumps(answer_schema(context), ensure_ascii=False))
        used = envelope.get("modelUsage")
        model = next(iter(used)) if isinstance(used, dict) and len(used) == 1 else self.model_name
        provenance = Provenance(method=self.method, model_name=model, prompt_version=self.prompt_version)
        return parse_answer(envelope.get("structured_output"), context, provenance, backend="Claude")

    def health_check(self) -> tuple[bool, str]:
        """Whether the command exists; it does not check the login, which would use the subscription."""
        found = shutil.which(self._command[0])
        if found is None:
            return False, f"The '{self._command[0]}' command was not found. Install Claude Code or set PIE_CLAUDE_COMMAND."
        return True, f"claude found at {found} (model {self.model_name})."

    def _run(self, content: str, prompt: str, schema: str) -> dict:
        executable = shutil.which(self._command[0])
        if executable is None:
            raise ExtractorError(self.health_check()[1])
        arguments = [
            executable,
            *self._command[1:],
            "-p",
            "--model", self.model_name,
            "--output-format", "json",
            "--json-schema", schema,
            "--tools", "",
            "--strict-mcp-config",
            "--setting-sources", "",
            "--disable-slash-commands",
            "--no-session-persistence",
        ]  # fmt: skip
        env = {key: value for key, value in os.environ.items() if key.upper() in _ENV_ALLOWED}
        with tempfile.TemporaryDirectory(prefix="pie-claude-") as folder:  # 0700
            prompt_file = Path(folder) / "prompt.md"
            prompt_file.write_text(prompt, encoding="utf-8")
            empty = Path(folder) / "empty"
            empty.mkdir()
            try:
                done = subprocess.run(
                    [*arguments, "--system-prompt-file", str(prompt_file)],
                    input=content.encode("utf-8"),
                    capture_output=True,
                    cwd=empty,
                    env=env,
                    timeout=self._timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ExtractorError(f"Claude did not answer in {self._timeout_seconds:g} s.") from exc
            except OSError as exc:
                raise ExtractorError(f"Could not run the Claude command: {exc.strerror or type(exc).__name__}.") from exc
        try:
            envelope = json.loads(done.stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise ExtractorError(f"Claude returned no JSON (exit code {done.returncode}).") from exc
        if not isinstance(envelope, dict):
            raise ExtractorError("Claude returned an unexpected envelope.")
        if done.returncode != 0 or envelope.get("is_error"):
            detail = " ".join(str(envelope.get("result") or envelope.get("subtype") or "").split())
            raise ExtractorError(f"Claude failed (exit code {done.returncode}): {detail[:200] or 'no detail'}")
        return envelope
