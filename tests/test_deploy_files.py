"""Deploy files for the Debian homelab: POSIX sh wrappers and hardened systemd units."""

import configparser
import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.xfail(reason="deploy files not written yet (PR 19)", strict=True)

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
SCRIPTS = ["pie", "pie-mcp-wrapper", "pie-ingest-all"]
UNITS = ["pie-ingest.service", "pie-ingest.timer", "pie-backup.service", "pie-backup.timer"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_wrappers_are_posix_sh_with_private_umask(name):
    path = DEPLOY / "bin" / name
    data = path.read_bytes()
    assert b"\r\n" not in data, "scripts must keep LF line endings"
    text = data.decode("utf-8")
    assert text.startswith("#!/bin/sh\n")
    assert "set -eu" in text
    assert "umask 077" in text
    assert "PIE_HOME" in text
    if shutil.which("sh"):
        subprocess.run(["sh", "-n", str(path)], check=True)


def test_mcp_wrapper_never_writes_to_stdout():
    text = (DEPLOY / "bin" / "pie-mcp-wrapper").read_text(encoding="utf-8")
    code = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert not any(line.lstrip().startswith(("echo", "printf")) and ">&2" not in line for line in code)
    assert code[-1].startswith("exec ")


@pytest.mark.parametrize("name", [u for u in UNITS if u.endswith(".service")])
def test_systemd_services_have_hardening_keys(name):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read(DEPLOY / "systemd" / name, encoding="utf-8")
    service = parser["Service"]
    assert service["Type"] == "oneshot"
    assert service["UMask"] == "0077"
    for key in ("MemoryMax", "CPUQuota", "Nice", "IOSchedulingClass", "NoNewPrivileges", "ProtectSystem"):
        assert key in service, key
    assert service["NoNewPrivileges"] == "true"
    assert "Environment" in service and "PIE_HOME=" in service["Environment"]


@pytest.mark.parametrize("name", [u for u in UNITS if u.endswith(".timer")])
def test_systemd_timers_are_persistent(name):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read(DEPLOY / "systemd" / name, encoding="utf-8")
    assert parser["Timer"]["Persistent"] == "true"
    assert parser["Install"]["WantedBy"] == "timers.target"


@pytest.mark.skipif(os.name != "posix", reason="runs the sh script")
def test_ingest_all_runs_each_configured_source(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "sources.conf").write_text(
        "# name folder\nobsidian /srv/sync/obsidian\n\ndocumentos  /srv/sync/docs com espaco\n", encoding="utf-8"
    )
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "fake-pie"
    fake.write_text(f'#!/bin/sh\nprintf "%s|" "$@" >> "{calls}"\necho >> "{calls}"\n', encoding="utf-8")
    fake.chmod(0o755)
    env = {**os.environ, "PIE_HOME": str(home), "PIE_BIN": str(fake)}

    subprocess.run(["sh", str(DEPLOY / "bin" / "pie-ingest-all")], check=True, env=env)

    assert calls.read_text(encoding="utf-8").splitlines() == [
        "index|ingest|/srv/sync/obsidian|--source|obsidian|",
        "index|ingest|/srv/sync/docs com espaco|--source|documentos|",
    ]


def test_deploy_guide_covers_install_ssh_and_pilot():
    guide = (Path(__file__).resolve().parents[1] / "docs" / "deploy-homelab.md").read_text(encoding="utf-8")
    for needle in (
        "uv sync --frozen --extra mcp",
        "restrict,command=",
        "BatchMode=yes",
        "sources.conf",
        "/usr/bin/time -v",
    ):
        assert needle in guide, needle
