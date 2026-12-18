"""Exercise wheel resources and CLI away from the source checkout.

Usage: python tests/smoke_installed_wheel.py dist/<package>.whl
Dependencies must already be installed in the invoking Python environment.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

SMOKE_CODE = r'''
import os
import sys
from pathlib import Path

target = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(target))
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
for name in list(os.environ):
    if name.startswith("PIE_"):
        os.environ.pop(name)
os.environ["PIE_HOME"] = str(Path.cwd() / "data")

from click.testing import CliRunner
from personal_intelligence_engine.app import config
from personal_intelligence_engine.app.adapters.local_llm_extractor import _PROMPT_PATH
from personal_intelligence_engine.app.cli.commands import cli

assert Path(config.__file__).resolve().is_relative_to(target), config.__file__
expected_migrations = int(sys.argv[2])
assert len(list(config.Config().migrations_dir.glob("*.sql"))) == expected_migrations
from personal_intelligence_engine.index.database import INDEX_MIGRATIONS_DIR, open_index_database

expected_index_migrations = int(sys.argv[3])
assert Path(INDEX_MIGRATIONS_DIR).resolve().is_relative_to(target), INDEX_MIGRATIONS_DIR
assert len(list(INDEX_MIGRATIONS_DIR.glob("*.sql"))) == expected_index_migrations
index_db = open_index_database(Path.cwd() / "index-smoke.db")
index_db.run_migrations()
assert index_db.pending_migrations() == []
index_db.close()
assert _PROMPT_PATH.is_file(), "Versioned LLM prompt missing from installed package"
runner = CliRunner()
for args in [
    ["--version"],
    ["doctor"],
    ["add", "Decidi testar o pacote instalado", "--project", "Teste", "--type", "decision"],
    ["entries", "list"],
    ["search", "pacote"],
    ["report", "project", "--project", "Teste"],
    ["backup", "create"],
    ["export", "json"],
    ["evaluate", "extraction", "--backend", "fake", "--min-score", "0.5"],
]:
    result = runner.invoke(cli, args)
    assert result.exit_code == 0, (args, result.output, result.exception)
print("Installed wheel smoke passed: migrations, index schema, prompt, CLI, reports, backup, export and evaluation.")
'''


_SOURCE_MIGRATIONS = Path(__file__).resolve().parents[1] / "personal_intelligence_engine" / "app" / "migrations"
_SOURCE_INDEX_MIGRATIONS = Path(__file__).resolve().parents[1] / "personal_intelligence_engine" / "index" / "migrations"


def main():
    wheel = Path(sys.argv[1]).resolve()
    if not wheel.is_file() or wheel.suffix != ".whl":
        raise ValueError("Pass a built .whl file.")
    with tempfile.TemporaryDirectory(prefix="pie_wheel_") as work:
        target = Path(work) / "installed"
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--no-deps", "--target", str(target), str(wheel)],
            check=True,
        )
        # The installed package must ship every migration in the source tree.
        expected = len(list(_SOURCE_MIGRATIONS.glob("*.sql")))
        expected_index = len(list(_SOURCE_INDEX_MIGRATIONS.glob("*.sql")))
        subprocess.run(
            [sys.executable, "-I", "-c", SMOKE_CODE, str(target), str(expected), str(expected_index)],
            cwd=work,
            check=True,
        )


if __name__ == "__main__":
    main()
