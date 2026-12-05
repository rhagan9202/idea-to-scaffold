"""`launcher.py`: start the app, wait until it answers, run the held-out tests, stop the app (R9). The programs here
are real processes on this machine; `tests/integration/launcher/` runs it as the gate does."""
from __future__ import annotations

import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from idea_to_scaffold import checks, launcher

POSIX = pytest.mark.skipif(os.name == "nt", reason="process groups and signals, as on POSIX")


def _py(code: str) -> str:
    return subprocess.list2cmdline([sys.executable, "-c", code])


def _program(**settings: object) -> dict:
    return {"name": "api", "command": "run", "cwd": "/tree", "ready": "http://127.0.0.1:8000/", "wait": 60, **settings}


def _asked(**settings: object) -> str:
    return json.dumps({"programs": [_program()], "command": "pytest", "wrap": None, **settings})


# --- what the gate asks for ----------------------------------------------------------------------------------------

def test_r9_the_launcher_reads_what_the_gate_wrote():
    assert launcher.parse(_asked()) == {"programs": [_program()], "command": "pytest", "wrap": None}
    assert launcher.parse(_asked(wrap=["unshare", "--mount"]))["wrap"] == ["unshare", "--mount"]
    assert launcher.parse(_asked(programs=[_program(wait=0.5), _program(name="web")]))["programs"][1]["name"] == "web"


@pytest.mark.parametrize("text", [
    None, 3, "", "not json", "[]", "null", '"text"',
    _asked(command=""), _asked(command="  "), _asked(command=None), _asked(command=["pytest"]),
    _asked(programs=[]), _asked(programs=None), _asked(programs={"api": {}}), _asked(programs=["api"]),
    _asked(programs=[_program(name="")]), _asked(programs=[_program(name=None)]),
    _asked(programs=[_program(command="")]), _asked(programs=[_program(command=3)]),
    _asked(programs=[_program(cwd="")]), _asked(programs=[_program(ready="")]),
    _asked(programs=[_program(wait=0)]), _asked(programs=[_program(wait=-1)]), _asked(programs=[_program(wait="60")]),
    _asked(programs=[_program(wait=True)]), _asked(programs=[_program(wait=None)]),
    _asked(programs=[_program(), _program(ready=None)]),
    _asked(wrap=[]), _asked(wrap="unshare"), _asked(wrap=["unshare", 3]), _asked(wrap={}),
])
def test_r9_anything_else_is_not_guessed_at(text):
    assert launcher.parse(text) is None


def test_r9_a_request_without_wrap_has_none():
    asked = json.loads(_asked())
    del asked["wrap"]
    assert launcher.parse(json.dumps(asked))["wrap"] is None


def test_r9_the_numbers_the_launcher_works_with():
    assert (launcher.VARIABLE, launcher.NOT_READY, launcher.BAD_SETTINGS) == ("ITS_APP", 69, 78)
    assert (launcher.POLL, launcher.ANSWER, launcher.GRACE, launcher.SHOWN) == (0.2, 2.0, 2.0, 40)
    assert launcher.GRACE < checks.KILL_GRACE  # a timed-out check's launcher has time to kill what ignores it


# --- what a program is given ---------------------------------------------------------------------------------------

def test_r9_a_program_gets_the_checks_environment_without_the_runners_variables_or_its_own():
    environ = {"PATH": "/bin", "DB_HOST": "127.0.0.1", "DB_PORT": "5432", "HOME": "/h",
               "PYTHONPATH": "/box", "PYTHONHOME": "/x", "VIRTUAL_ENV": "/v", "NODE_OPTIONS": "--import x",
               "NODE_PATH": "/n", "PYTEST_ADDOPTS": "--junitxml=r", "PLAYWRIGHT_JUNIT_OUTPUT_FILE": "r",
               "ITS_APP": "{}", "ITS_HELD_OUT": "/box", "ITS_TREE": "/tree", "ITS_SANDBOX_COMMAND": "x"}
    assert launcher.program_env(environ) == {"PATH": "/bin", "DB_HOST": "127.0.0.1", "DB_PORT": "5432", "HOME": "/h"}


def test_r9_a_variable_that_only_looks_like_one_of_those_is_kept():
    environ = {"MY_PYTHONPATH": "a", "PYTEST": "b", "ITS": "c", "NODE_OPTION": "d", "XITS_APP": "e"}
    assert launcher.program_env(environ) == environ


def _wait(proc: subprocess.Popen) -> int:
    try:
        return proc.wait(timeout=20)
    finally:
        launcher.stop([proc])


def test_r9_a_program_starts_in_its_folder_with_that_environment_and_its_output_in_its_log(tmp_path):
    (tmp_path / "api").mkdir()
    code = "import os; print(os.path.basename(os.getcwd()), os.environ.get('DB_PORT'), os.environ.get('ITS_TREE'))"
    program = _program(command=_py(code), cwd=str(tmp_path / "api"))
    log = tmp_path / "0.log"
    environ = {**os.environ, "DB_PORT": "5544", "ITS_TREE": "/tree"}
    assert _wait(launcher.start(program, environ, None, log)) == 0
    assert log.read_text().split() == ["api", "5544", "None"]


def test_r9_a_programs_errors_go_to_its_log_too_and_it_has_no_input(tmp_path):
    code = "import sys; sys.stderr.write('bad ' + repr(sys.stdin.read())); sys.exit(4)"
    log = tmp_path / "0.log"
    assert _wait(launcher.start(_program(command=_py(code), cwd=str(tmp_path)), os.environ, None, log)) == 4
    assert log.read_text() == "bad ''"


@POSIX
def test_r9_a_program_is_in_a_process_group_of_its_own(tmp_path):
    proc = launcher.start(_program(command="sleep 30", cwd=str(tmp_path)), os.environ, None, tmp_path / "0.log")
    try:
        assert os.getpgid(proc.pid) == proc.pid != os.getpgid(0)
    finally:
        launcher.stop([proc])


@POSIX
def test_r9_wrapped_the_program_is_run_by_the_nested_sandbox_from_its_environment(tmp_path):
    shown = "import json, os; print(json.dumps({k: v for k, v in os.environ.items() if k.startswith('ITS_')}))"
    wrap = [sys.executable, "-c", shown]
    environ = {**os.environ, "ITS_SANDBOX_UNSHARE": "/u", "ITS_SANDBOX_SETPRIV": "/s", "ITS_SANDBOX_PYTHON": "/p",
               "ITS_SANDBOX_LOOPBACK": "lo", "ITS_SANDBOX_FORWARD": "[]", "ITS_HELD_OUT": "/box"}
    log = tmp_path / "0.log"
    assert _wait(launcher.start(_program(command="serve --now", cwd=str(tmp_path)), environ, wrap, log)) == 0
    assert json.loads(log.read_text()) == {
        "ITS_SANDBOX_COMMAND": "serve --now", "ITS_SANDBOX_UID": str(os.getuid()), "ITS_SANDBOX_GID": str(os.getgid()),
        "ITS_SANDBOX_UNSHARE": "/u", "ITS_SANDBOX_SETPRIV": "/s", "ITS_SANDBOX_PYTHON": "/p",
        "ITS_SANDBOX_LOOPBACK": "lo"}


@POSIX
def test_r9_wrapped_a_sandbox_variable_the_check_doesnt_have_is_left_out(tmp_path):
    shown = "import os; print(sorted(k for k in os.environ if k.startswith('ITS_')))"
    environ = {k: v for k, v in os.environ.items() if not k.startswith("ITS_")}
    log = tmp_path / "0.log"
    assert _wait(launcher.start(_program(command="x", cwd=str(tmp_path)), environ, [sys.executable, "-c", shown], log)) == 0
    assert log.read_text().strip() == "['ITS_SANDBOX_COMMAND', 'ITS_SANDBOX_GID', 'ITS_SANDBOX_UID']"


def test_r9_a_program_whose_folder_is_missing_cant_be_started(tmp_path):
    with pytest.raises(OSError):
        launcher.start(_program(cwd=str(tmp_path / "gone")), os.environ, None, tmp_path / "0.log")


# --- whether it answers --------------------------------------------------------------------------------------------

class _Answers(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
        code = int(self.path.strip("/") or 200)
        if code == 302:
            self.send_response(302)
            self.send_header("Location", "/200")
            self.end_headers()
            return
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def served():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Answers)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_r9_an_address_that_answers_with_a_success_is_ready(served):
    assert launcher.answer(served + "/") is None
    assert launcher.answer(served + "/204") is None
    assert launcher.answer(served + "/302") is None  # a redirect that ends in a success


@pytest.mark.parametrize("code", [400, 404, 500, 503])
def test_r9_an_address_that_answers_with_an_error_is_not_ready_and_says_which(served, code):
    assert launcher.answer(f"{served}/{code}") == f"it answered {code}"


def test_r9_an_address_nothing_listens_at_is_not_ready(served):
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        port = taken.getsockname()[1]
    why = launcher.answer(f"http://127.0.0.1:{port}/")
    # Windows doesn't refuse at once: the connection is given up on when the time to answer is over
    assert why and ("refused" in why.lower() or (os.name == "nt" and "timed out" in why.lower()))


def test_r9_an_address_that_is_not_one_is_not_ready():
    assert launcher.answer("not an address")


def test_r9_an_address_that_never_answers_is_given_up_on(served):
    import socket
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        start = time.monotonic()
        why = launcher.answer(f"http://127.0.0.1:{silent.getsockname()[1]}/", timeout=0.3)
    assert why and "timed out" in why and time.monotonic() - start < 5


def test_r9_no_proxy_is_asked_for_an_address_on_this_machine(served, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert launcher.answer(served + "/") is None


class _Proc:
    def __init__(self, *codes: int | None) -> None:
        self.codes = list(codes)

    def poll(self) -> int | None:
        return self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_r9_a_program_that_answers_at_once_is_ready_without_waiting():
    clock = _Clock()
    asked: list[str] = []
    ready = launcher.wait_ready(_program(), _Proc(None), ask=lambda url: asked.append(url), clock=clock, sleep=clock.sleep)
    assert ready is None and asked == ["http://127.0.0.1:8000/"] and clock.slept == []


def test_r9_a_program_is_asked_again_until_it_answers():
    clock = _Clock()
    answers = ["refused", "refused", None]
    assert launcher.wait_ready(_program(), _Proc(None), ask=lambda url: answers.pop(0), clock=clock,
                               sleep=clock.sleep) is None
    assert clock.slept == [0.2, 0.2]


def test_r9_a_program_that_never_answers_is_given_its_time_and_no_more():
    clock = _Clock()
    why = launcher.wait_ready(_program(wait=1), _Proc(None), ask=lambda url: "connection refused", clock=clock,
                              sleep=clock.sleep)
    assert why == "api didn't answer at http://127.0.0.1:8000/ within 1 s (connection refused)"
    assert len(clock.slept) == 5 and clock.now == pytest.approx(101.0)


def test_r9_a_program_that_answers_on_its_last_try_is_ready():
    clock = _Clock()
    answers = ["no"] * 5 + [None]
    assert launcher.wait_ready(_program(wait=1), _Proc(None), ask=lambda url: answers.pop(0), clock=clock,
                               sleep=clock.sleep) is None


def test_r9_a_program_that_ends_is_not_waited_for():
    clock = _Clock()
    asked: list[str] = []
    why = launcher.wait_ready(_program(), _Proc(None, 3), ask=lambda url: asked.append(url) or "refused", clock=clock,
                              sleep=clock.sleep)
    assert why == "api ended before it was ready (exit code 3)" and len(asked) == 1


def test_r9_a_program_that_ended_cleanly_before_answering_is_still_not_ready():
    assert launcher.wait_ready(_program(), _Proc(0), ask=lambda url: None) == "api ended before it was ready (exit code 0)"


# --- stopping ------------------------------------------------------------------------------------------------------

def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # a process that ended and wasn't waited for is still listed
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def _gone(pid: int) -> bool:
    end = time.monotonic() + 10
    while _alive(pid) and time.monotonic() < end:
        time.sleep(0.05)
    return not _alive(pid)


@POSIX
def test_r9_stopping_ends_a_program_and_what_it_started(tmp_path):
    child = tmp_path / "child.pid"
    code = (f"import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            f"open({str(child)!r}, 'w').write(str(p.pid)); time.sleep(60)")
    proc = launcher.start(_program(command=_py(code), cwd=str(tmp_path)), os.environ, None, tmp_path / "0.log")
    end = time.monotonic() + 10
    while not (child.exists() and child.read_text()) and time.monotonic() < end:
        time.sleep(0.05)
    launcher.stop([proc])
    assert proc.returncode is not None and _gone(int(child.read_text()))


@POSIX
def test_r9_a_program_that_ignores_being_asked_is_killed_after_its_grace(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "GRACE", 0.5)
    ready = tmp_path / "ready"
    code = (f"import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); open({str(ready)!r}, 'w').write('x'); "
            "time.sleep(60)")
    proc = launcher.start(_program(command=f"exec {_py(code)}", cwd=str(tmp_path)), os.environ, None, tmp_path / "0.log")
    end = time.monotonic() + 10
    while not ready.exists() and time.monotonic() < end:
        time.sleep(0.05)
    start = time.monotonic()
    launcher.stop([proc])
    assert proc.returncode == -signal.SIGKILL and 0.4 < time.monotonic() - start < 5


@POSIX
def test_r9_a_program_that_ends_when_asked_isnt_waited_for(tmp_path):
    procs = [launcher.start(_program(command="exec sleep 60", cwd=str(tmp_path)), os.environ, None, tmp_path / f"{n}.log")
             for n in range(3)]
    start = time.monotonic()
    launcher.stop(procs)
    assert [p.returncode for p in procs] == [-signal.SIGTERM] * 3 and time.monotonic() - start < launcher.GRACE - 0.5


@POSIX
def test_r9_a_program_asked_to_stop_has_its_grace_to_clean_up_though_its_shell_is_gone_at_once(tmp_path):
    # a dev server under a shell: the shell ends on TERM, the server takes a moment to remove its lock
    ready, lock = tmp_path / "ready", tmp_path / "lock"
    code = ("import pathlib, signal, sys, time\n"
            "def end(*a):\n    time.sleep(0.5); pathlib.Path(sys.argv[2]).unlink(); sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, end)\n"
            "pathlib.Path(sys.argv[2]).write_text('x'); pathlib.Path(sys.argv[1]).write_text('x')\n"
            "time.sleep(60)\n")
    (tmp_path / "server.py").write_text(code)
    command = f"{subprocess.list2cmdline([sys.executable, 'server.py', str(ready), str(lock)])} & wait"
    proc = launcher.start(_program(command=command, cwd=str(tmp_path)), os.environ, None, tmp_path / "0.log")
    end = time.monotonic() + 10
    while not ready.exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert lock.exists()
    start = time.monotonic()
    launcher.stop([proc])
    assert not lock.exists()                       # it was left to finish
    assert 0.4 < time.monotonic() - start < launcher.GRACE + 1.5
    assert proc.returncode is not None


@POSIX
def test_r9_stopping_keeps_each_programs_exit_code(tmp_path):
    code = ("import pathlib, signal, sys, time; signal.signal(signal.SIGTERM, lambda *a: sys.exit(7)); "
            "pathlib.Path(sys.argv[1]).write_text('x'); time.sleep(60)")
    procs = [launcher.start(_program(command=f"exec {_py(code)} ready{n}", cwd=str(tmp_path)), os.environ, None,
                            tmp_path / f"{n}.log") for n in range(2)]
    end = time.monotonic() + 20
    while not all((tmp_path / f"ready{n}").exists() for n in range(2)) and time.monotonic() < end:
        time.sleep(0.05)
    launcher.stop(procs)
    assert [p.returncode for p in procs] == [7, 7]


@POSIX
def test_r9_a_running_program_is_still_there_and_an_ended_one_is_collected_with_its_code(tmp_path):
    procs = [launcher.start(_program(command="exec sleep 60", cwd=str(tmp_path)), os.environ, None, tmp_path / f"{n}.log")
             for n in range(2)]
    assert launcher._left(procs) is True and [p.returncode for p in procs] == [None, None]
    os.killpg(procs[0].pid, signal.SIGKILL)
    end = time.monotonic() + 10
    while procs[0].returncode is None and time.monotonic() < end:
        assert launcher._left(procs) is True  # the other one is
        time.sleep(0.02)
    assert [p.returncode for p in procs] == [-signal.SIGKILL, None]
    os.killpg(procs[1].pid, signal.SIGTERM)
    end = time.monotonic() + 10
    while launcher._left(procs) is not False and time.monotonic() < end:
        time.sleep(0.02)
    # nothing is left once both are collected: an ended process that nobody collected would still count
    assert launcher._left(procs) is False and launcher._left([]) is False
    assert [p.returncode for p in procs] == [-signal.SIGKILL, -signal.SIGTERM]


def test_r9_how_often_the_launcher_looks_for_stopped_programs():
    assert launcher.STOP_POLL == 0.05 and launcher.STOP_POLL < launcher.GRACE


@POSIX
def test_r9_stopping_a_program_that_already_ended_is_fine(tmp_path):
    proc = launcher.start(_program(command="true", cwd=str(tmp_path)), os.environ, None, tmp_path / "0.log")
    proc.wait(timeout=10)
    launcher.stop([proc])
    launcher.stop([])
    assert proc.returncode == 0


# --- what it printed -----------------------------------------------------------------------------------------------

def test_r9_the_end_of_what_a_program_printed_is_shown(tmp_path):
    log = tmp_path / "0.log"
    log.write_bytes("".join(f"line {n}\r\n" for n in range(100)).encode())
    assert launcher.tail(log) == "\n".join(f"line {n}" for n in range(60, 100))
    assert launcher.tail(log, 2) == "line 98\nline 99"


def test_r9_a_program_that_printed_nothing_is_said_to_have(tmp_path):
    (tmp_path / "empty.log").write_bytes(b"\n\n")
    assert launcher.tail(tmp_path / "empty.log") == "(it printed nothing)"
    assert launcher.tail(tmp_path / "missing.log") == "(it printed nothing)"


def test_r9_bytes_that_are_not_text_dont_stop_the_log_being_shown(tmp_path):
    (tmp_path / "0.log").write_bytes(b"ok \xff\xfe\n")
    assert launcher.tail(tmp_path / "0.log").startswith("ok ")


def test_r9_a_programs_output_is_shown_under_its_name(tmp_path):
    (tmp_path / "0.log").write_text("listening\n")
    said: list[str] = []
    launcher.show(said.append, "api", tmp_path / "0.log")
    assert said == ["[its] app: what api printed:\nlistening"]


# --- the whole run -------------------------------------------------------------------------------------------------

# A plain TCP server: http.server's own looks up this machine's name as it binds, which is slow on macOS.
SERVER = ("import http.server, os, socketserver, sys\n"
          "class H(http.server.SimpleHTTPRequestHandler):\n"
          "    def log_message(self, *a): pass\n"
          "print('serving', flush=True)\n"
          "socketserver.ThreadingTCPServer.allow_reuse_address = True\n"
          "socketserver.ThreadingTCPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n")
FETCH = ("import sys, urllib.request as u; "
         "print(u.build_opener(u.ProxyHandler({})).open(sys.argv[1], timeout=10).read().decode())")


def _port() -> int:
    import socket
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return free.getsockname()[1]


@pytest.fixture
def site(tmp_path: Path) -> dict:
    """A folder with a page, the program that serves it and where."""
    (tmp_path / "web").mkdir()
    (tmp_path / "web/page.txt").write_text("the page")
    (tmp_path / "server.py").write_text(SERVER)
    port = _port()
    url = f"http://127.0.0.1:{port}/page.txt"
    return {"name": "web", "command": subprocess.list2cmdline([sys.executable, str(tmp_path / "server.py"), str(port)]),
            "cwd": str(tmp_path / "web"), "ready": url, "wait": 20, "port": port}


def _run(programs: list[dict], command: str, monkeypatch, **more: object) -> tuple[int, list[str]]:
    said: list[str] = []
    environ = {**os.environ, "ITS_APP": json.dumps({"programs": programs, "command": command, "wrap": None, **more})}
    code = launcher.main(environ, said.append)
    return code, said


def test_r9_the_tests_run_once_the_app_answers_and_their_exit_code_is_the_launchers(site, tmp_path, monkeypatch, capfd):
    code, said = _run([site], _py(FETCH) + " " + site["ready"], monkeypatch)
    assert code == 0 and said == []
    assert "the page" in capfd.readouterr().out
    assert launcher.answer(site["ready"], timeout=1) is not None  # stopped afterwards


def test_r9_failing_tests_fail_the_launcher_with_their_code_and_show_what_the_app_printed(site, monkeypatch):
    code, said = _run([site], _py("import sys; sys.exit(7)"), monkeypatch)
    assert code == 7 and said == ["[its] app: what web printed:\nserving"]
    assert launcher.answer(site["ready"], timeout=1) is not None


def test_r9_the_tests_get_the_checks_whole_environment(site, tmp_path, monkeypatch):
    out = tmp_path / "env.txt"
    code = f"import os; open({str(out)!r}, 'w').write(os.environ['ITS_HELD_OUT'] + ' ' + os.environ['PYTEST_ADDOPTS'])"
    monkeypatch.setenv("ITS_HELD_OUT", "/box")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-q")
    assert _run([site], _py(code), monkeypatch)[0] == 0
    assert out.read_text() == "/box -q"


def test_r9_programs_start_in_the_order_written_each_once_the_one_before_answers(site, tmp_path, monkeypatch):
    second = {**site, "name": "after", "port": _port()}
    second["ready"] = f"http://127.0.0.1:{second['port']}/page.txt"
    # the second program only starts if the first already answers
    check = f"import sys, urllib.request as u; u.build_opener(u.ProxyHandler({{}})).open({site['ready']!r}, timeout=5)"
    (tmp_path / "second.py").write_text(check + "\n" + SERVER)
    second["command"] = subprocess.list2cmdline([sys.executable, str(tmp_path / "second.py"), str(second["port"])])
    code, said = _run([site, second], _py(FETCH) + " " + second["ready"], monkeypatch)
    assert code == 0 and said == []
    assert launcher.answer(site["ready"], timeout=1) is not None and launcher.answer(second["ready"], timeout=1) is not None


def test_r9_a_program_that_never_answers_fails_the_run_before_any_test(site, tmp_path, monkeypatch):
    ran = tmp_path / "ran"
    silent = {**site, "command": _py("import time; print('starting up'); time.sleep(60)"), "wait": 1}
    code, said = _run([silent], _py(f"open({str(ran)!r}, 'w')"), monkeypatch)
    assert code == launcher.NOT_READY and not ran.exists()
    assert said[0].startswith(f"[its] app: web didn't answer at {site['ready']} within 1 s (")
    assert said[1].startswith("[its] app: what web printed:")


def test_r9_a_program_that_ends_at_once_fails_the_run_and_shows_what_it_printed(site, tmp_path, monkeypatch):
    broken = {**site, "command": _py("import sys; print('no such table: runs'); sys.exit(2)")}
    code, said = _run([broken], "exit 0", monkeypatch)
    assert code == launcher.NOT_READY
    assert said == ["[its] app: web ended before it was ready (exit code 2)",
                    "[its] app: what web printed:\nno such table: runs"]


def test_r9_the_first_program_is_stopped_when_the_second_never_gets_ready(site, monkeypatch):
    broken = {**site, "name": "api", "command": _py("import sys; sys.exit(1)"),
              "ready": f"http://127.0.0.1:{_port()}/"}
    code, said = _run([site, broken], "exit 0", monkeypatch)
    assert code == launcher.NOT_READY and said[0] == "[its] app: api ended before it was ready (exit code 1)"
    assert launcher.answer(site["ready"], timeout=1) is not None


def test_r9_a_folder_that_is_not_in_the_tree_starts_nothing(site, tmp_path, monkeypatch):
    gone = {**site, "cwd": str(tmp_path / "gone")}
    code, said = _run([gone], "exit 0", monkeypatch)
    assert code == launcher.BAD_SETTINGS and said == [f"[its] app: web's folder {tmp_path / 'gone'} isn't in the tree"]


def test_r9_a_program_that_cant_be_started_fails_the_run_and_says_why(site, monkeypatch):
    def refuse(*args: object, **kwargs: object) -> None:
        raise OSError("no more processes")
    monkeypatch.setattr(launcher, "start", refuse)
    code, said = _run([site], "exit 0", monkeypatch)
    assert code == launcher.NOT_READY and said == ["[its] app: web couldn't be started: no more processes"]


@pytest.mark.parametrize("value", [None, "", "not json", "{}"])
def test_r9_without_what_the_gate_writes_nothing_is_started(value, monkeypatch):
    said: list[str] = []
    environ = {"PATH": os.environ["PATH"], **({"ITS_APP": value} if value is not None else {})}
    assert launcher.main(environ, said.append) == launcher.BAD_SETTINGS
    assert said == ["[its] app: ITS_APP isn't what the gate writes, so nothing was started"]


def test_r9_run_as_a_program_it_reads_its_own_environment_and_prints_what_it_says(site, tmp_path):
    asked = json.dumps({"programs": [{**site, "command": _py("import sys; print('boom'); sys.exit(5)")}],
                        "command": "exit 0", "wrap": None})
    done = subprocess.run([sys.executable, "-I", launcher.__file__], env={**os.environ, "ITS_APP": asked},
                          capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert done.returncode == launcher.NOT_READY
    assert done.stdout.replace("\r\n", "\n") == ("[its] app: web ended before it was ready (exit code 5)\n"
                                                  "[its] app: what web printed:\nboom\n")


@POSIX
def test_r9_ended_by_the_gate_the_launcher_stops_the_app_on_its_way_out(site, tmp_path):
    asked = json.dumps({"programs": [site], "command": "sleep 60", "wrap": None})
    proc = subprocess.Popen([sys.executable, "-I", launcher.__file__], env={**os.environ, "ITS_APP": asked},
                            cwd=tmp_path, stdout=subprocess.DEVNULL, start_new_session=True)
    end = time.monotonic() + 20
    while launcher.answer(site["ready"], timeout=1) is not None and time.monotonic() < end:
        time.sleep(0.1)
    assert launcher.answer(site["ready"], timeout=1) is None
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=20) == 128 + signal.SIGTERM
    assert launcher.answer(site["ready"], timeout=1) is not None
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # the `sleep` the launcher was running, when it is still there
    except ProcessLookupError:
        pass


def test_r9_the_launcher_uses_nothing_but_the_standard_library():
    source = Path(launcher.__file__).read_text(encoding="utf-8")
    imported = {line.split()[1].split(".")[0] for line in source.splitlines() if line.startswith(("import ", "from "))}
    assert imported <= {"__future__", "json", "os", "signal", "subprocess", "sys", "tempfile", "time", "urllib",
                        "collections", "pathlib", "typing"}


# --- asked to end while a program is being started -----------------------------------------------------------------

def test_r9_asked_to_end_the_launcher_leaves_at_once():
    with pytest.raises(SystemExit) as left:
        launcher._ended(15, None)
    assert left.value.code == 128 + 15


@POSIX
def test_r9_asked_to_end_while_a_program_starts_the_launcher_stops_that_program_too(site, monkeypatch):
    started: list[subprocess.Popen] = []
    real = launcher.start

    def start(*args: object) -> subprocess.Popen:
        proc = real(*args)                    # the program is running, and not yet on the list of what to stop
        started.append(proc)
        launcher._ended(signal.SIGTERM, None)  # the gate's TERM arrives here: it is held, not raised
        return proc
    monkeypatch.setattr(launcher, "start", start)
    with pytest.raises(SystemExit) as left:
        _run([site], "exit 0", monkeypatch)
    assert left.value.code == 128 + signal.SIGTERM
    assert len(started) == 1 and started[0].poll() is not None  # stopped, and waited for
    assert launcher._starting == {"held": None}


def test_r9_a_program_that_cant_be_started_leaves_nothing_held(site, monkeypatch):
    def refuse(*args: object) -> None:
        raise OSError("no more processes")
    monkeypatch.setattr(launcher, "start", refuse)
    assert _run([site], "exit 0", monkeypatch)[0] == launcher.NOT_READY
    assert launcher._starting == {"held": None}
    with pytest.raises(SystemExit):
        launcher._ended(15, None)


def test_r9_a_program_started_without_being_asked_to_end_runs_the_tests(site, monkeypatch):
    assert _run([site], "exit 4", monkeypatch)[0] == 4 and launcher._starting == {"held": None}


def test_r9_a_log_folder_that_cant_be_removed_doesnt_change_what_the_launcher_ends_with(site, monkeypatch):
    """On Windows a program that is still ending holds its log open, and removing the folder fails."""
    import shutil
    import tempfile
    made: list[str] = []
    real = tempfile.TemporaryDirectory

    class Held(real):  # type: ignore[type-arg]
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self.name)

        @classmethod
        def _rmtree(cls, name, ignore_errors=False, **more):  # what tempfile calls to remove the folder
            if not ignore_errors:
                raise PermissionError(32, "The process cannot access the file because it is being used", name)
    monkeypatch.setattr(launcher.tempfile, "TemporaryDirectory", Held)
    try:
        assert _run([site], "exit 4", monkeypatch)[0] == 4
    finally:
        for folder in made:
            shutil.rmtree(folder, ignore_errors=True)
    assert len(made) == 1
