"""A sandboxed check reaches the ports the gate carried in, and no other (R12): the real sandbox, a real server."""
from __future__ import annotations

import shlex
import socket
import sys
import threading
from pathlib import Path

import pytest

from idea_to_scaffold import relay, sandbox
from idea_to_scaffold.checks import Check, Settings, run_check

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="no user namespaces here (sandbox.available)")

# Connect to a port on loopback, send a word, and write down the answer, or the error, in a file the test reads.
REACH = ("import pathlib, socket, sys\n"
         "try:\n"
         "    s = socket.create_connection(('127.0.0.1', int(sys.argv[1])), 5); s.sendall(b'ping'); s.shutdown(1)\n"
         "    out = s.recv(100).decode()\n"
         "except OSError as exc:\n"
         "    out = type(exc).__name__\n"
         "pathlib.Path(sys.argv[2]).write_text(out)\n")


class Server:
    def __init__(self, word: bytes) -> None:
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.word = word
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            with conn:
                conn.sendall(self.word + b":" + conn.recv(100))


@pytest.fixture
def servers():
    made = [Server(b"database"), Server(b"other")]
    yield made
    for server in made:
        server.listener.close()


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    folder = tmp_path / "tree"
    folder.mkdir()
    (folder / "reach.py").write_text(REACH)
    return folder


def _reach(tree: Path, port: int, settings: Settings, **how) -> tuple[dict, str]:
    seen = tree / f"seen-{port}.txt"
    seen.unlink(missing_ok=True)
    command = f"{shlex.quote(sys.executable)} reach.py {port} {seen.name}"
    result = run_check(Check("test", command), tree, settings, sandbox=sandbox.Sandbox("require", []), **how)
    return result, seen.read_text() if seen.exists() else ""


def test_r12_a_sandboxed_check_reaches_the_port_the_gate_carried_in(tree, servers):
    with relay.Bridge([servers[0].port]) as bridge:
        settings = Settings(values=((relay.VARIABLE, bridge.variable),))
        result, seen = _reach(tree, servers[0].port, settings)
    assert result["passed"] and result["sandbox"] == "on", result
    assert seen == "database:ping"


def test_r12_and_no_other_port_of_the_leads_machine(tree, servers):
    with relay.Bridge([servers[0].port]) as bridge:
        settings = Settings(values=((relay.VARIABLE, bridge.variable),))
        result, seen = _reach(tree, servers[1].port, settings)
    assert result["passed"] and seen == "ConnectionRefusedError"


def test_r12_without_the_gates_containers_a_sandboxed_check_still_reaches_nothing(tree, servers):
    result, seen = _reach(tree, servers[0].port, Settings())
    assert result["passed"] and seen == "ConnectionRefusedError"


def test_r12_setup_which_keeps_the_network_reaches_the_port_as_it_is(tree, servers):
    with relay.Bridge([servers[0].port]) as bridge:
        settings = Settings(values=((relay.VARIABLE, bridge.variable),))
        result, seen = _reach(tree, servers[0].port, settings, network=True)
    assert result["passed"], result
    assert seen == "database:ping"


def test_r12_two_ports_carried_in_both_answer(tree, servers):
    with relay.Bridge([s.port for s in servers]) as bridge:
        settings = Settings(values=((relay.VARIABLE, bridge.variable),))
        assert _reach(tree, servers[0].port, settings)[1] == "database:ping"
        assert _reach(tree, servers[1].port, settings)[1] == "other:ping"


def test_r12_a_variable_the_sandbox_cant_read_fails_the_check_before_it_runs(tree, servers):
    result, seen = _reach(tree, servers[0].port, Settings(values=((relay.VARIABLE, "nonsense"),)))
    assert not result["passed"] and result["exit_code"] == 125 and seen == ""


def test_r12_once_the_bridge_is_closed_the_port_in_the_sandbox_answers_nothing(tree, servers):
    bridge = relay.Bridge([servers[0].port])
    settings = Settings(values=((relay.VARIABLE, bridge.variable),))
    bridge.close()
    result, seen = _reach(tree, servers[0].port, settings)
    assert result["passed"] and seen in ("", "ConnectionResetError", "BrokenPipeError")

