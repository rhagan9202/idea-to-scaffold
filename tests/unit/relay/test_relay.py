"""The relay that carries the ports of the gate's containers into a sandboxed check (R12): each half on real
sockets, and every way a connection or a start can go wrong."""
from __future__ import annotations

import errno
import json
import os
import socket
import sys
import threading
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold import relay

pytestmark = pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or sys.platform == "win32",
                                reason="the relay runs where the sandbox does: Unix sockets")


class Echo:
    """A TCP server on loopback that answers each connection with `reply(what it was sent)` once the client stops
    sending."""

    def __init__(self, reply=lambda data: b"echo:" + data) -> None:
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(16)
        self.port = self.listener.getsockname()[1]
        self.reply = reply
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while chunk := conn.recv(65536):
                data += chunk
            conn.sendall(self.reply(data))

    def close(self) -> None:
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()


@pytest.fixture
def echo():
    server = Echo()
    yield server
    server.close()


def _ask(connect, data: bytes) -> bytes:
    """Send `data`, say that is all, and read everything that comes back."""
    with connect() as conn:
        conn.settimeout(20)
        conn.sendall(data)
        conn.shutdown(socket.SHUT_WR)
        out = b""
        while chunk := conn.recv(65536):
            out += chunk
        return out


def _turned_away(connect, data: bytes) -> bool:
    """Whether the connection ends with nothing: closed straight away, or reset as the client speaks."""
    try:
        return _ask(connect, data) == b""
    except OSError:
        return True


def _stop(listener: socket.socket) -> None:
    """Close a listener so that a thread waiting in accept wakes (Linux needs the shutdown; macOS refuses it)."""
    try:
        listener.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    listener.close()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# --- the variable ------------------------------------------------------------------------------------------------------

def test_r12_the_variable_names_each_port_and_its_socket():
    assert relay.parse('[[5432, "/tmp/its-net-x/5432.sock"], [3000, "/tmp/its-net-x/3000.sock"]]') == [
        (5432, "/tmp/its-net-x/5432.sock"), (3000, "/tmp/its-net-x/3000.sock")]
    assert relay.parse("[]") == []
    assert relay.parse('[[1, "a"], [65535, "b"]]') == [(1, "a"), (65535, "b")]


def test_r12_a_port_named_twice_keeps_its_first_socket():
    assert relay.parse('[[5432, "/a"], [5432, "/b"]]') == [(5432, "/a")]


@pytest.mark.parametrize("text", [
    None, 5, "", "not json", "{}", '"x"', "5", "[5432]", '[[5432]]', '[[5432, "/a", 1]]', '[["5432", "/a"]]',
    '[[0, "/a"]]', '[[65536, "/a"]]', '[[-1, "/a"]]', '[[true, "/a"]]', '[[5432.0, "/a"]]', '[[5432, ""]]',
    '[[5432, 7]]', '[[5432, null]]', '[{"port": 5432}]', '[[5432, "/a\\u0000b"]]', '[[5432, "/a"], "x"]',
])
def test_r12_a_variable_that_isnt_a_list_of_port_and_socket_is_refused_whole(text):
    assert relay.parse(text) is None


@given(st.one_of(st.none(), st.integers(), st.text(max_size=80),
                 st.recursive(st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=8)),
                              lambda inner: st.lists(inner, max_size=3), max_leaves=10).map(json.dumps)))
def test_r12_reading_the_variable_never_raises_and_gives_only_usable_routes(text):
    routes = relay.parse(text)
    assert routes is None or all(isinstance(port, int) and 0 < port < 65536 and isinstance(path, str) and path
                                 for port, path in routes)
    assert routes is None or len({port for port, _ in routes}) == len(routes)


# --- the outside half: a Unix socket for each port -----------------------------------------------------------------

def test_r12_a_connection_to_the_bridges_socket_reaches_the_port_and_the_answer_comes_back(echo):
    with relay.Bridge([echo.port]) as bridge:
        assert bridge.routes == [(echo.port, os.path.join(bridge.folder, f"{echo.port}.sock"))]
        assert relay.parse(bridge.variable) == bridge.routes
        assert _ask(relay.to_unix(bridge.routes[0][1]), b"hello") == b"echo:hello"


def test_r12_a_megabyte_each_way_arrives_whole(echo):
    data = os.urandom(1 << 20)
    with relay.Bridge([echo.port]) as bridge:
        assert _ask(relay.to_unix(bridge.routes[0][1]), data) == b"echo:" + data


def test_r12_many_connections_at_once_each_get_their_own_answer(echo):
    with relay.Bridge([echo.port]) as bridge:
        answers: dict[int, bytes] = {}

        def one(n: int) -> None:
            answers[n] = _ask(relay.to_unix(bridge.routes[0][1]), f"client {n}".encode())
        threads = [threading.Thread(target=one, args=(n,)) for n in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert answers == {n: f"echo:client {n}".encode() for n in range(20)}


def test_r12_each_port_has_a_socket_of_its_own_and_a_repeat_adds_none(echo):
    second = Echo(lambda data: b"second:" + data)
    try:
        with relay.Bridge([echo.port, second.port, echo.port]) as bridge:
            assert [port for port, _ in bridge.routes] == [echo.port, second.port]
            assert _ask(relay.to_unix(bridge.routes[0][1]), b"a") == b"echo:a"
            assert _ask(relay.to_unix(bridge.routes[1][1]), b"b") == b"second:b"
    finally:
        second.close()


def test_r12_a_port_nothing_listens_on_closes_the_connection_as_a_refusal_would():
    with relay.Bridge([_free_port()]) as bridge:
        assert _turned_away(relay.to_unix(bridge.routes[0][1]), b"anyone?")


def test_r12_a_server_that_hangs_up_first_ends_the_connection(echo):
    echo.reply = lambda data: b""
    with relay.Bridge([echo.port]) as bridge:
        assert _ask(relay.to_unix(bridge.routes[0][1]), b"x") == b""


def test_r12_a_client_that_vanishes_mid_conversation_doesnt_stop_the_next_one(echo):
    with relay.Bridge([echo.port]) as bridge:
        gone = relay.to_unix(bridge.routes[0][1])()
        gone.sendall(b"half a")
        gone.close()  # no shutdown: it just goes
        assert _ask(relay.to_unix(bridge.routes[0][1]), b"next") == b"echo:next"


def test_r12_closing_the_bridge_removes_its_sockets_and_refuses_new_connections(echo):
    bridge = relay.Bridge([echo.port])
    path = bridge.routes[0][1]
    assert Path(path).exists() and Path(bridge.folder).name.startswith("its-net-")
    assert oct(Path(bridge.folder).stat().st_mode & 0o777) == "0o700"  # only the lead's own user reaches them
    bridge.close()
    assert not Path(bridge.folder).exists()
    with pytest.raises(OSError):
        relay.to_unix(path)()
    bridge.close()  # twice is fine


def test_r12_a_bridge_that_cant_open_a_socket_leaves_nothing_behind(echo, monkeypatch, tmp_path):
    made = tmp_path / "its-net-made"
    made.mkdir()
    monkeypatch.setattr(relay.tempfile, "mkdtemp", lambda prefix: str(made))
    (made / "9.sock").mkdir()  # the second port's socket can't be bound here
    with pytest.raises(OSError):
        relay.Bridge([echo.port, 9])
    assert not made.exists()


def test_r12_connecting_to_a_socket_that_isnt_there_raises_and_leaks_no_socket(tmp_path):
    with pytest.raises(OSError):
        relay.to_unix(str(tmp_path / "nothing.sock"))()
    with pytest.raises(OSError):
        relay.to_tcp("127.0.0.1", _free_port())()


def test_r12_a_carried_connection_has_no_time_limit_once_it_is_made(echo):
    made = relay._settle(relay.to_tcp("127.0.0.1", echo.port))()
    try:
        assert made.gettimeout() is None  # a database may say nothing for a long while
        assert relay.to_tcp("127.0.0.1", echo.port)().gettimeout() == relay.CONNECT_TIMEOUT
    finally:
        made.close()


# --- the inside half: the port itself, in the sandbox's namespace ---------------------------------------------------

def test_r12_the_inside_half_listens_on_the_port_and_passes_on_to_the_socket(echo):
    port = _free_port()
    with relay.Bridge([echo.port]) as bridge:
        listeners = relay.listen([(port, bridge.routes[0][1])])
        assert [(listener.getsockname(), path) for listener, path in listeners] == [
            (("127.0.0.1", port), bridge.routes[0][1])]
        serving = threading.Thread(target=relay.serve_all, args=(listeners,), daemon=True)
        serving.start()
        assert _ask(relay.to_tcp("127.0.0.1", port), b"through both halves") == b"echo:through both halves"
        _stop(listeners[0][0])
        serving.join(10)
        assert not serving.is_alive()  # it serves until its listeners are closed, then ends


def test_r12_a_port_already_taken_is_left_out_because_it_is_reachable_as_it_is(echo):
    free = _free_port()
    listeners = relay.listen([(echo.port, "/nowhere"), (free, "/somewhere")])
    try:
        assert [(listener.getsockname()[1], path) for listener, path in listeners] == [(free, "/somewhere")]
    finally:
        for listener, _ in listeners:
            listener.close()
    assert relay.listen([(echo.port, "/nowhere")]) == []


def test_r12_any_other_failure_to_listen_raises_and_closes_what_was_opened(monkeypatch):
    opened: list[socket.socket] = []
    real = socket.socket
    first, second = _free_port(), _free_port()

    def tracked(*args, **kwargs):
        made = real(*args, **kwargs)
        opened.append(made)
        return made
    monkeypatch.setattr(relay.socket, "socket", tracked)
    with pytest.raises(OSError) as caught:
        relay.listen([(first, "/a"), (second, "/b")], host="192.0.2.1")  # not an address of this machine
    assert caught.value.errno != errno.EADDRINUSE and len(opened) == 1 and opened[0].fileno() == -1
    opened.clear()

    class Denied(real):
        def bind(self, address):
            raise OSError(errno.EACCES, "denied")

    def second_is_denied(*args, **kwargs):
        made = (Denied if opened else real)(*args, **kwargs)
        opened.append(made)
        return made
    monkeypatch.setattr(relay.socket, "socket", second_is_denied)
    with pytest.raises(OSError) as caught:
        relay.listen([(first, "/a"), (second, "/b")])  # the first opens, the second can't: both end closed
    assert caught.value.errno == errno.EACCES and len(opened) == 2 and all(made.fileno() == -1 for made in opened)


def test_r12_a_socket_that_has_gone_closes_the_checks_connection():
    port = _free_port()
    listeners = relay.listen([(port, "/nowhere/at/all.sock")])
    threading.Thread(target=relay.serve_all, args=(listeners,), daemon=True).start()
    try:
        assert _turned_away(relay.to_tcp("127.0.0.1", port), b"x")
    finally:
        listeners[0][0].close()


# --- the program the sandbox runs ---------------------------------------------------------------------------------------

def test_r12_main_refuses_a_variable_it_cant_read(monkeypatch):
    assert relay.main({}) == 2 and relay.main({relay.VARIABLE: "nonsense"}) == 2
    monkeypatch.delenv(relay.VARIABLE, raising=False)
    assert relay.main() == 2
    monkeypatch.setenv(relay.VARIABLE, "[]")
    assert relay.main() == 0  # read from the environment when none is given


def test_r12_main_fails_when_a_port_cant_be_opened(monkeypatch):
    def broken(routes):
        raise OSError(errno.EACCES, "no")
    monkeypatch.setattr(relay, "listen", broken)
    assert relay.main({relay.VARIABLE: '[[5432, "/a"]]'}) == 3


def test_r12_main_with_nothing_to_open_leaves_no_process_behind(echo, monkeypatch):
    monkeypatch.setattr(relay, "detach", lambda: pytest.fail("nothing to serve"))
    assert relay.main({relay.VARIABLE: "[]"}) == 0
    assert relay.main({relay.VARIABLE: json.dumps([[echo.port, "/a"]])}) == 0  # taken: reachable as it is


def test_r12_main_returns_once_the_ports_are_open_and_the_process_left_behind_serves(monkeypatch):
    port = _free_port()
    served: list[list[tuple[socket.socket, str]]] = []
    monkeypatch.setattr(relay, "detach", lambda: False)  # the process the sandbox waits for
    monkeypatch.setattr(relay, "serve_all", lambda listeners: pytest.fail("the parent doesn't serve"))
    assert relay.main({relay.VARIABLE: json.dumps([[port, "/a"]])}) == 0

    class Left(Exception):
        pass

    def leave(code):
        raise Left(code)
    monkeypatch.setattr(relay, "detach", lambda: True)  # the process left behind
    monkeypatch.setattr(relay, "serve_all", served.append)
    monkeypatch.setattr(relay.os, "_exit", leave)
    other = _free_port()
    with pytest.raises(Left) as left:
        relay.main({relay.VARIABLE: json.dumps([[other, "/b"]])})
    assert left.value.args == (0,)
    assert [(listener.getsockname()[1], path) for listener, path in served[0]] == [(other, "/b")]
    served[0][0][0].close()


def test_r12_detach_leaves_a_child_in_a_session_of_its_own_with_no_output(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(relay.os, "fork", lambda: 4242)
    assert relay.detach() is False  # the parent: nothing else happens to it
    monkeypatch.setattr(relay.os, "fork", lambda: 0)
    monkeypatch.setattr(relay.os, "setsid", lambda: calls.append(("setsid",)))
    monkeypatch.setattr(relay.os, "open", lambda path, flags: calls.append(("open", path, flags)) or 99)
    monkeypatch.setattr(relay.os, "dup2", lambda a, b: calls.append(("dup2", a, b)))
    monkeypatch.setattr(relay.os, "close", lambda fd: calls.append(("close", fd)))
    assert relay.detach() is True
    assert calls == [("setsid",), ("open", os.devnull, os.O_RDWR), ("dup2", 99, 0), ("dup2", 99, 1), ("dup2", 99, 2),
                     ("close", 99)]


def _processes_with(mark: str, socket_path: str) -> list[int]:
    """The processes started from the text that carries `mark`, or told about `socket_path`: read from /proc where
    there is one (the program's text and its variables, whole), else from `ps`."""
    import subprocess
    found: list[int] = []
    proc = Path("/proc")
    if (proc / "self" / "cmdline").exists():
        for entry in proc.iterdir():
            if not entry.name.isdigit() or int(entry.name) == os.getpid():
                continue
            for name, needle in (("cmdline", mark), ("environ", socket_path)):
                try:
                    if needle.encode() in (entry / name).read_bytes():
                        found.append(int(entry.name))
                        break
                except OSError:
                    continue
        return found
    listing = subprocess.run(["ps", "-ww", "-eo", "pid,args"], capture_output=True, text=True).stdout
    return [int(line.split()[0]) for line in listing.splitlines() if mark in line]


def test_r12_run_as_a_program_it_opens_the_port_and_returns_while_a_process_keeps_serving(echo, tmp_path):
    """The file's own text, run the way the sandbox runs it: `python -I -c`."""
    import signal
    import subprocess
    import uuid
    port = _free_port()
    # A mark at the start of the program's text, so the process left behind can be found and ended.
    mark = f"its-test-{uuid.uuid4().hex}"
    source = f"# {mark}\n" + Path(relay.__file__).read_text(encoding="utf-8")
    with relay.Bridge([echo.port]) as bridge:
        env = {**os.environ, relay.VARIABLE: json.dumps([[port, bridge.routes[0][1]]])}
        done = subprocess.run([sys.executable, "-I", "-c", source], env=env, capture_output=True, timeout=30)
        assert done.returncode == 0 and done.stdout == b"" and done.stderr == b""
        try:
            assert _ask(relay.to_tcp("127.0.0.1", port), b"from a program") == b"echo:from a program"
        finally:
            left = _processes_with(mark, bridge.routes[0][1])
            seen = subprocess.run(["ps", "-ww", "-eo", "pid,ppid,user,args"], capture_output=True, text=True).stdout
            for pid in left:
                os.kill(pid, signal.SIGKILL)
        # one process kept serving after the program returned
        assert len(left) == 1, [line[:150] for line in seen.splitlines() if "python" in line.lower()]
    bad = subprocess.run([sys.executable, "-I", "-c", source], env={**os.environ, relay.VARIABLE: "x"}, timeout=30)
    assert bad.returncode == 2


def test_r12_copying_to_a_side_that_has_already_gone_ends_quietly():
    source, feeder = socket.socketpair()
    sink, other = socket.socketpair()
    feeder.sendall(b"late")
    feeder.close()
    sink.close()  # nothing can be sent to it, and it can't be told there is no more
    relay.pump(source, sink)
    source.close()
    other.close()


def test_r12_copying_passes_on_every_byte_then_says_there_is_no_more():
    source, feeder = socket.socketpair()
    sink, reader = socket.socketpair()
    feeder.sendall(b"abc")
    feeder.sendall(b"def")
    feeder.shutdown(socket.SHUT_WR)
    relay.pump(source, sink)
    reader.settimeout(10)
    got = b""
    while chunk := reader.recv(100):  # ends only because pump said there is no more
        got += chunk
    assert got == b"abcdef"
    reader.sendall(b"back")  # only that direction ended: the answer can still come the other way
    assert sink.recv(100) == b"back"
    for each in (source, feeder, sink, reader):
        each.close()


def test_r12_closing_a_bridge_whose_listener_is_already_gone_still_removes_the_folder(echo):
    bridge = relay.Bridge([echo.port])
    bridge._listeners[0].close()
    bridge.close()
    assert not Path(bridge.folder).exists()


def test_r12_no_thread_of_the_relay_keeps_its_from_exiting(echo, monkeypatch):
    """Every thread is a daemon: a connection still open when the gate is done must not hold the process."""
    started: list[bool] = []

    class Watched(threading.Thread):
        def start(self) -> None:
            started.append(self.daemon)
            super().start()
    monkeypatch.setattr(relay.threading, "Thread", Watched)
    port = _free_port()
    with relay.Bridge([echo.port]) as bridge:           # one thread serving the socket
        listeners = relay.listen([(port, bridge.routes[0][1])])
        serving = threading.Thread(target=relay.serve_all, args=(listeners,), daemon=True)
        serving.start()                                  # and one serving the port
        assert _ask(relay.to_tcp("127.0.0.1", port), b"x") == b"echo:x"  # each half: one to carry, one for the way back
        _stop(listeners[0][0])
        serving.join(10)
    assert len(started) == 8 and all(started), started  # the test's own thread is counted too


def test_r12_the_sizes_the_relay_works_with():
    assert relay.CHUNK == 65536 and relay.BACKLOG == 64 and relay.CONNECT_TIMEOUT == 10.0
    assert relay.VARIABLE == "ITS_SANDBOX_FORWARD" and relay.LOOPBACK == "127.0.0.1"


def test_r12_the_sandbox_is_handed_this_files_own_text_to_run():
    from idea_to_scaffold import sandbox
    assert sandbox.ids()["ITS_SANDBOX_RELAY"] == Path(relay.__file__).read_text(encoding="utf-8")
    assert 'if [ -n "$ITS_SANDBOX_FORWARD" ]; then "$ITS_SANDBOX_PYTHON" -I -c "$ITS_SANDBOX_RELAY" || exit 125; fi' in sandbox.SCRIPT
