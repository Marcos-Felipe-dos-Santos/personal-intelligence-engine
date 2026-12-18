"""The Ollama adapter is optional and must not load with the CLI by default."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ADAPTER = "personal_intelligence_engine.app.adapters.local_llm_extractor"


@pytest.mark.xfail(strict=True, reason="main.py and commands.py import the Ollama adapter eagerly")
def test_cli_import_does_not_load_llm_adapter():
    code = f"import sys, personal_intelligence_engine.app.cli.commands; print({_ADAPTER!r} in sys.modules)"
    env = {**os.environ, "PYTHON_DOTENV_DISABLED": "1", "PYTHONPATH": str(_REPO_ROOT)}
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    assert completed.stdout.strip() == "False"
