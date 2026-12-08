"""A check that needs the network fails in the gate's sandbox with whatever its own tool prints. The result then
says that the sandbox has no network (issue 65)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.checks import Check, no_network_note, run_check
from idea_to_scaffold.sandbox import COMMAND_VAR

NOTE = ("[its] verify ran in the gate's sandbox, which has no network (only the gate's own containers answer there), "
        "and its output reads like a call to the network that failed. A check that needs the network can't pass its "
        "gate or its land; its done --clean runs it the same way. gate.sandbox_network: true in package.yaml, set on "
        "the integration branch, gives every check the network")
DOCKER = ('target api: failed to solve: failed to fetch oauth token: Post "https://auth.docker.io/token": dial tcp: '
          "lookup auth.docker.io on 127.0.0.53:53: read udp 127.0.0.1:42984->127.0.0.53:53: read: connection refused")


@pytest.mark.parametrize("output", [
    DOCKER,
    "curl: (6) Could not resolve host: example.org",
    "ssh: Could not resolve hostname github.com: Temporary failure in name resolution",
    "socket.gaierror: [Errno -2] Name or service not known",
    "error: failed to lookup address information: Try again",
    "dial tcp: lookup registry.npmjs.org: no such host",
    "Error: getaddrinfo EAI_AGAIN registry.npmjs.org",
    "npm error code ENOTFOUND",
    "connect ENETUNREACH 104.16.0.35:443",
    "OSError: [Errno 101] Network is unreachable",
    "nodename nor servname provided, or not known",
])
def test_output_that_reads_like_a_failed_network_call_gets_the_note(output):
    assert no_network_note("verify", f"before\n{output}\nafter") == NOTE


@pytest.mark.parametrize("output", [
    "", "1 failed, 3 passed", "AssertionError: expected 200, got 500",
    "connection refused",  # a service of the project's own that isn't up says this too
    "psycopg.OperationalError: connection to server at 127.0.0.1, port 5432 failed",
    "lookup table on disk", "the network", "getaddrinfos", "MY_ENOTFOUND_FLAG",
])
def test_other_failures_get_no_note(output):
    assert no_network_note("verify", output) is None


def test_the_note_names_the_check():
    assert no_network_note("web:test", DOCKER).startswith("[its] web:test ran in the gate's sandbox, ")


@given(st.text())
def test_any_output_is_read_without_raising(output):
    note = no_network_note("verify", output)
    assert note is None or note == NOTE


class Box:
    """A sandbox that runs the command as it is: what `run_check` is told is all that matters here."""

    def __init__(self, *, network: bool = False, active: bool = True):
        self.network, self.active = network, active
        self.state = "on" if active else "unavailable"

    def refusal(self):
        return None

    def wrap(self, extra=(), *, network=None):
        if not self.active:
            return None
        run = f"import os, subprocess, sys; sys.exit(subprocess.call(os.environ[{COMMAND_VAR!r}], shell=True))"
        return [sys.executable, "-c", run]


def says(text: str, code: int = 1) -> str:
    """A command that prints `text` and ends with `code`."""
    return f"{json.dumps(sys.executable)} -c {json.dumps(f'print({text!r}); raise SystemExit({code})')}"


def test_a_sandboxed_check_that_fails_on_the_network_says_the_sandbox_has_none(tmp_path: Path):
    result = run_check(Check("verify", says(DOCKER)), tmp_path, sandbox=Box())
    assert not result["passed"] and result["no_network"] is True and result["sandbox"] == "on"
    assert result["output"].splitlines() == [DOCKER, NOTE]


def test_a_check_that_fails_for_another_reason_is_left_as_it_is(tmp_path: Path):
    result = run_check(Check("verify", says("1 failed")), tmp_path, sandbox=Box())
    assert not result["passed"] and "no_network" not in result and result["output"].strip() == "1 failed"


def test_a_check_that_passes_gets_no_note_whatever_it_printed(tmp_path: Path):
    result = run_check(Check("verify", says(DOCKER, 0)), tmp_path, sandbox=Box())
    assert result["passed"] and "no_network" not in result and result["output"] == ""


@pytest.mark.parametrize(("box", "network"), [
    (None, None),                       # no sandbox: its done, in place
    (Box(active=False), None),          # a sandbox that doesn't work here
    (Box(network=True), None),          # gate.sandbox_network: true
    (Box(), True),                      # setup, which always has the network
])
def test_a_check_that_had_the_network_gets_no_note(tmp_path: Path, box, network):
    result = run_check(Check("verify", says(DOCKER)), tmp_path, sandbox=box, network=network)
    assert not result["passed"] and "no_network" not in result and result["output"].strip() == DOCKER


def test_a_check_told_to_run_without_the_network_in_a_sandbox_that_has_it_gets_the_note(tmp_path: Path):
    result = run_check(Check("verify", says(DOCKER)), tmp_path, sandbox=Box(network=True), network=False)
    assert result["no_network"] is True and result["output"].splitlines()[-1] == NOTE
