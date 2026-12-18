""".env loading must be explicit and scoped to PIE_HOME."""

from pathlib import Path

import pytest

from personal_intelligence_engine.app import config as config_module
from personal_intelligence_engine.app.config import Config

_ENV_NAMES = ("PIE_HOME", "PIE_DATABASE_PATH", "PIE_LOG_LEVEL", "PYTHON_DOTENV_DISABLED")


@pytest.fixture
def clean_env(monkeypatch):
    """Unset variables so teardown removes anything load_dotenv sets during the test."""
    for name in _ENV_NAMES:
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)
    return monkeypatch


def _write_env(path: Path, **values: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")
    return path


@pytest.mark.xfail(strict=True, reason="load_environment does not exist; .env is loaded on import")
def test_repo_env_ignored_when_pie_home_set(clean_env, tmp_path):
    home = tmp_path / "home"
    project_env = _write_env(tmp_path / "repo" / ".env", PIE_DATABASE_PATH=str(tmp_path / "elsewhere.db"))
    clean_env.setenv("PIE_HOME", str(home))

    loaded = config_module.load_environment(project_env_file=project_env)

    assert loaded == []
    assert Config().database_path == home.resolve() / "pie.db"


@pytest.mark.xfail(strict=True, reason="load_environment does not exist; .env is loaded on import")
def test_pie_home_env_file_is_loaded(clean_env, tmp_path):
    home = tmp_path / "home"
    home_env = _write_env(home / ".env", PIE_LOG_LEVEL="DEBUG")
    clean_env.setenv("PIE_HOME", str(home))

    loaded = config_module.load_environment(project_env_file=tmp_path / "missing.env")

    assert loaded == [home_env]
    assert Config().log_level == "DEBUG"


@pytest.mark.xfail(strict=True, reason="load_environment does not exist; .env is loaded on import")
def test_pie_home_from_project_env_still_works(clean_env, tmp_path):
    home = tmp_path / "home"
    project_env = _write_env(tmp_path / "repo" / ".env", PIE_HOME=str(home))

    loaded = config_module.load_environment(project_env_file=project_env)

    assert loaded == [project_env]
    assert Config().pie_home == home.resolve()


@pytest.mark.xfail(strict=True, reason="load_environment does not exist; .env is loaded on import")
def test_dotenv_disabled_loads_nothing(clean_env, tmp_path):
    project_env = _write_env(tmp_path / "repo" / ".env", PIE_LOG_LEVEL="DEBUG")
    clean_env.setenv("PYTHON_DOTENV_DISABLED", "1")

    assert config_module.load_environment(project_env_file=project_env) == []
    assert Config().log_level == "INFO"
