"""A check that calls the network, run for real in the gate's sandbox, where there is none (issue 65): the gate's
result says so, in JSON and in text."""
from __future__ import annotations

from pathlib import Path

import pytest

from idea_to_scaffold import sandbox
from idea_to_scaffold.checks import Check, run_check
from idea_to_scaffold.cli import main

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, run_json
from ...unit.checks.test_no_network import NOTE
from ..components.test_red_on_parent_components import set_command

needs_sandbox = pytest.mark.skipif(not sandbox.available(), reason="no user namespaces here (sandbox.available)")
# Asks for the address of a host. In a namespace with only loopback no resolver answers, whatever the machine has.
CALLS = ("import socket\ntry:\n    socket.getaddrinfo('registry.npmjs.org', 443)\n"
         "except OSError as exc:\n    raise SystemExit(f'gaierror: {exc}')\nraise SystemExit('reached the network')")


@needs_sandbox
def test_a_real_sandboxed_check_that_calls_the_network_fails_with_the_note(tmp_path: Path):
    result = run_check(Check("verify", py(CALLS)), tmp_path, sandbox=sandbox.Sandbox("auto", []))
    assert not result["passed"] and result["sandbox"] == "on" and result["no_network"] is True, result
    lines = result["output"].splitlines()
    assert lines[0].startswith("gaierror: ") and lines[-1] == NOTE


@pytest.fixture
def calls(repo: Path) -> Path:  # noqa: F811
    """The Streak repository, whose test command calls the network, with a branch for T-2.1."""
    set_command(repo, "test", py(CALLS))
    git(repo, "commit", "-qam", "a test command that calls the network")
    git(repo, "checkout", "-q", "-b", "claude/T-2.1-work")
    (repo / "src/streak/store.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "work [T-2.1]")
    return repo


@needs_sandbox
def test_its_gate_says_that_the_check_had_no_network(calls: Path, capsys):
    code, out = run_json(capsys, "gate", "HEAD", str(calls))
    assert code == 5 and out["reason"] == "check_failed", out
    failed = [c for c in out["checks"] if not c["passed"]]
    assert [c["name"] for c in failed] == ["test"] and failed[0]["no_network"] is True
    assert failed[0]["output"].splitlines()[-1] == NOTE.replace("verify", "test", 1)


@needs_sandbox
def test_its_gate_prints_the_note_under_the_failed_check(calls: Path, capsys):
    capsys.readouterr()
    assert main(["gate", "HEAD", str(calls)]) == 5
    printed = capsys.readouterr()
    assert NOTE.replace("verify", "test", 1) in " ".join((printed.out + printed.err).split())
