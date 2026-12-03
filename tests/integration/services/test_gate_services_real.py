"""The gate against real containers (R12, R14): a check reaches the database the gate started, nothing is left
afterwards, and a gate run without Docker fails and says so.

The check runs once without the sandbox and once in it (`gate.sandbox: require`), where the database's port is
the only thing on the network it can reach (`relay.py`)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from idea_to_scaffold.containers import POSTGRES

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field
from ..stacks.real import real_tools

pytestmark = real_tools

COMPOSE = f"""services:
  db:
    image: {POSTGRES.reference}
    environment: {{POSTGRES_USER: app, POSTGRES_PASSWORD: app, POSTGRES_DB: app}}
    ports: ["127.0.0.1:${{DB_PORT:-5432}}:5432"]
    healthcheck: {{test: ["CMD-SHELL", "pg_isready -U app -d app"], interval: 1s, timeout: 3s, retries: 60}}
"""
# The test command connects to the database it was told about and writes down the port it reached.
REACH = ("import os, pathlib, socket; s = socket.create_connection((os.environ['DB_HOST'], int(os.environ['DB_PORT'])), 10); "
         "s.close(); pathlib.Path({seen!r}).write_text(os.environ['DB_PORT'])")


def _projects() -> set[str]:
    exe = shutil.which("docker")
    assert exe
    out = subprocess.run([exe, "ps", "-a", "--filter", "label=com.docker.compose.project", "--format",
                          '{{.Label "com.docker.compose.project"}}'], capture_output=True, text=True, timeout=60)
    return {name for name in out.stdout.split("\n") if name.startswith("its-streak-")}


@pytest.fixture(params=["off", "require"])
def served(repo: Path, tmp_path: Path, request) -> Path:  # noqa: F811
    manifest = repo / "docs/planning/package.yaml"
    text = manifest.read_text()
    assert "\ngate:\n" in text
    text = text.replace("\ngate:\n", f"\ngate:\n  sandbox: {request.param}\n  services:\n    start: [db]\n", 1)
    old = json.dumps(py("print(1)"))
    assert old in text
    manifest.write_text(text.replace(old, json.dumps(py(REACH.format(seen=str(tmp_path / "seen.txt"))))))
    (repo / "compose.yaml").write_text(COMPOSE)
    set_field(repo, "T-2.1", "Touches", "`src/**`")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a database for the gate")
    git(repo, "checkout", "-q", "-b", "claude/T-2.1-work")
    (repo / "src/streak/store.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "work [T-2.1]")
    return repo


def test_r12_real_a_check_reaches_the_database_the_gate_started_and_nothing_is_left(served, tmp_path, capsys):
    before = _projects()
    code, out = run_json(capsys, "gate", "HEAD", str(served))
    assert code == 0 and out["passed"], out
    port = out["services"][0]["port"]
    assert out["services"] == [{"service": "db", "port": port}] and port not in (0, 5432)
    assert (tmp_path / "seen.txt").read_text() == str(port)  # the check connected to it
    assert _projects() == before and not out["warnings"]
    wanted = "on" if "sandbox: require" in (served / "docs/planning/package.yaml").read_text() else None
    assert next(c for c in out["checks"] if c["name"] == "test").get("sandbox") == wanted


def test_r14_real_without_docker_running_the_gate_fails_and_says_so(served, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", f"unix://{tmp_path}/no-docker.sock")
    code, out = run_json(capsys, "gate", "HEAD", str(served))
    assert code == 5 and out["reason"] == "check_failed" and [c["name"] for c in out["checks"]] == ["services"], out
    assert out["checks"][0]["kind"] == "docker_not_running" and "Docker isn't running" in out["checks"][0]["output"]
    assert not (tmp_path / "seen.txt").exists() and not out["warnings"]


def test_r14_real_without_docker_installed_the_gate_fails_and_says_so(served, tmp_path, capsys, monkeypatch):
    only_git = tmp_path / "bin"  # a PATH with git on it and nothing else
    only_git.mkdir()
    (only_git / "git").symlink_to(shutil.which("git") or "")
    monkeypatch.setenv("PATH", str(only_git))
    assert shutil.which("docker") is None
    code, out = run_json(capsys, "gate", "HEAD", str(served))
    assert code == 5 and out["checks"][0]["kind"] == "docker_missing", out
    assert "Docker isn't installed (`docker` isn't on PATH)" in out["checks"][0]["output"]
