"""A check run with `gate.app` (R9): the gate's own `run_check` starts real programs, waits for them, runs the
command and stops them. `test_gate_app.py` has the settings and the commands around it."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from idea_to_scaffold import launcher, sandbox
from idea_to_scaffold.apps import Program
from idea_to_scaffold.checks import Check, Settings, run_check

SANDBOXED = pytest.mark.skipif(not sandbox.available(), reason="no user namespaces here (sandbox.available)")

# A program of the app: it answers /health, says where it runs (/where), what it was given (/env) and what it can
# see of a folder (/sees?<path>), and writes down that it started.
SERVE = '''import http.server, json, os, pathlib, socketserver, sys
port, name = int(sys.argv[1]), sys.argv[2]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/health": body = "ok"
        elif path == "/where": body = pathlib.Path.cwd().name
        elif path == "/env": body = json.dumps(dict(os.environ))
        elif path == "/sees":
            try: body = json.dumps(sorted(os.listdir(query)))
            except OSError as exc: body = type(exc).__name__
        else:
            self.send_error(404); return
        data = body.encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
        self.wfile.write(data)
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "started.log"), "a") as f: f.write(name + "\\n")
print(name, "is serving", flush=True)
socketserver.ThreadingTCPServer.allow_reuse_address = True
socketserver.ThreadingTCPServer(("127.0.0.1", port), H).serve_forever()
'''
# The check's command: fetch each address, write the answers down, and end with the code asked for.
ASK = '''import json, sys, urllib.request as u
opener = u.build_opener(u.ProxyHandler({}))
out = {}
for url in sys.argv[3:]:
    try: out[url] = opener.open(url, timeout=10).read().decode()
    except OSError as exc: out[url] = type(exc).__name__
open(sys.argv[1], "w").write(json.dumps(out))
print("asked", len(out))
sys.exit(int(sys.argv[2]))
'''


def _port() -> int:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return free.getsockname()[1]


def _cmd(*argv: object) -> str:
    return subprocess.list2cmdline([str(a) for a in argv])


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    folder = tmp_path / "tree"
    (folder / "apps/web").mkdir(parents=True)
    (folder / "apps/api").mkdir()
    (folder / "serve.py").write_text(SERVE)
    (folder / "ask.py").write_text(ASK)
    return folder


def _program(tree: Path, name: str, folder: str = "", wait: float = 30, port: int | None = None) -> Program:
    port = port or _port()
    return Program(name, _cmd(sys.executable, tree / "serve.py", port, name), f"http://127.0.0.1:{port}/health",
                   folder, wait)


def _base(program: Program) -> str:
    return program.ready.rsplit("/", 1)[0]


def _ask(tree: Path, *urls: str, code: int = 0) -> Check:
    return Check("acceptance", _cmd(sys.executable, tree / "ask.py", tree / "answers.json", code, *urls))


def _answers(tree: Path) -> dict:
    return json.loads((tree / "answers.json").read_text())


def _down(program: Program) -> bool:
    end = time.monotonic() + 10
    while launcher.answer(program.ready, timeout=1) is None and time.monotonic() < end:
        time.sleep(0.1)
    return launcher.answer(program.ready, timeout=1) is not None


# --- it runs -------------------------------------------------------------------------------------------------------

def test_r9_the_check_runs_with_the_app_up_and_the_app_is_gone_afterwards(tree):
    web = _program(tree, "web", "apps/web")
    result = run_check(_ask(tree, web.ready, _base(web) + "/where"), tree, app=[web])
    assert result == {"name": "acceptance", "command": result["command"], "exit_code": 0, "passed": True,
                      "output": "", "app": ["web"]}
    assert _answers(tree) == {web.ready: "ok", _base(web) + "/where": "web"}  # it ran in its folder
    assert _down(web)


def test_r9_a_program_without_a_folder_runs_in_the_tree(tree):
    web = _program(tree, "web")
    assert run_check(_ask(tree, _base(web) + "/where"), tree, app=[web])["passed"]
    assert _answers(tree) == {_base(web) + "/where": "tree"}


def test_r9_every_program_is_up_for_the_check_started_in_the_order_written(tree):
    api, web = _program(tree, "api", "apps/api"), _program(tree, "web", "apps/web")
    result = run_check(_ask(tree, api.ready, web.ready), tree, app=[api, web])
    assert result["passed"] and result["app"] == ["api", "web"], result
    assert _answers(tree) == {api.ready: "ok", web.ready: "ok"}
    assert (tree / "started.log").read_text().split() == ["api", "web"]
    assert _down(api) and _down(web)


def test_r9_without_an_app_a_check_is_run_as_before(tree):
    result = run_check(_ask(tree), tree)
    assert result["passed"] and "app" not in result and "app_not_ready" not in result
    assert not (tree / "started.log").exists()


def test_r9_nothing_the_launcher_made_is_left_behind(tree, tmp_path, monkeypatch):
    temp = tmp_path / "temp"
    temp.mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(temp))
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", None)
    web = _program(tree, "web")
    assert run_check(_ask(tree, web.ready), tree, Settings(env=("TMPDIR", "TEMP", "TMP")), app=[web])["passed"]
    assert list(temp.iterdir()) == []


# --- what the programs and the tests are given ---------------------------------------------------------------------

HELD_OUT = '''import json, os, urllib.request as u

def test_the_app_and_the_tests_are_given_what_is_theirs():
    env = json.loads(u.build_opener(u.ProxyHandler({{}})).open("{base}/env", timeout=10).read())
    assert env["DB_HOST"] == "127.0.0.1" and env["DB_PORT"] == "5433"
    assert [k for k in env if k.startswith(("ITS_", "PYTEST_"))] == []
    assert os.environ["ITS_HELD_OUT"] == os.path.dirname(os.path.abspath(__file__))
    assert os.environ["ITS_TREE"] and "PYTEST_ADDOPTS" in os.environ and os.environ["DB_PORT"] == "5433"
'''


@pytest.fixture
def box(tmp_path: Path) -> Path:
    folder = tmp_path / "its-held-out-x"
    folder.mkdir()
    return folder


def test_r9_the_app_gets_the_gates_database_but_not_the_runners_variables_or_where_the_tests_are(tree, box):
    web = _program(tree, "web")
    (box / "test_given.py").write_text(HELD_OUT.format(base=_base(web)))
    settings = Settings(values=(("DB_HOST", "127.0.0.1"), ("DB_PORT", "5433")))
    result = run_check(Check("acceptance", _cmd(sys.executable, "-m", "pytest", "-q") + " {held_out}"), tree,
                       settings, black_box=box, app=[web])
    assert result["passed"] and result["results"]["tests"] == 1 and result["app"] == ["web"], result


# --- when it doesn't -----------------------------------------------------------------------------------------------

def test_r9_a_program_that_ends_fails_the_check_before_the_command_runs_and_says_what_it_printed(tree):
    api = _program(tree, "api")
    broken = Program("web", _cmd(sys.executable, "-c", "import sys; print('no such module: vite'); sys.exit(3)"),
                     f"http://127.0.0.1:{_port()}/", "apps/web", 30)
    result = run_check(_ask(tree, api.ready), tree, app=[api, broken])
    assert (result["exit_code"], result["passed"], result["app_not_ready"]) == (launcher.NOT_READY, False, True)
    assert result["output"].splitlines() == ["[its] app: web ended before it was ready (exit code 3)",
                                             "[its] app: what web printed:", "no such module: vite"]
    assert not (tree / "answers.json").exists()  # the command never ran
    assert _down(api)                            # and the program that did start was stopped


def test_r9_a_program_that_never_answers_fails_the_check_once_its_wait_is_over(tree):
    port = _port()
    quiet = Program("web", _cmd(sys.executable, "-c", "import time; print('thinking', flush=True); time.sleep(60)"),
                    f"http://127.0.0.1:{port}/", "", 1)
    began = time.monotonic()
    result = run_check(_ask(tree), tree, app=[quiet])
    assert time.monotonic() - began < 30
    assert result["app_not_ready"] and not result["passed"]
    first = result["output"].splitlines()[0]
    assert first.startswith(f"[its] app: web didn't answer at http://127.0.0.1:{port}/ within 1 s (")
    assert result["output"].splitlines()[1:] == ["[its] app: what web printed:", "thinking"]
    assert not (tree / "answers.json").exists()


def test_r9_a_folder_the_tree_doesnt_have_fails_the_check_without_being_called_not_ready(tree):
    web = _program(tree, "web", "apps/gone")
    result = run_check(_ask(tree), tree, app=[web])
    assert result["exit_code"] == launcher.BAD_SETTINGS and not result["passed"] and "app_not_ready" not in result
    assert result["output"] == f"[its] app: web's folder {tree / 'apps/gone'} isn't in the tree"


def test_r9_a_failing_command_fails_the_check_with_its_own_code_and_shows_what_the_app_printed(tree):
    web = _program(tree, "web")
    result = run_check(_ask(tree, web.ready, code=1), tree, app=[web])
    assert (result["exit_code"], result["passed"]) == (1, False) and "app_not_ready" not in result
    assert result["output"].splitlines() == ["asked 1", "[its] app: what web printed:", "web is serving"]
    assert _down(web)


def test_r9_a_check_that_runs_out_of_time_is_a_timeout_and_its_app_is_stopped(tree):
    web = _program(tree, "web")
    slow = Check("acceptance", _cmd(sys.executable, "-c", "import time; time.sleep(60)"))
    result = run_check(slow, tree, Settings(timeout=3), app=[web])
    assert result["timed_out"] and not result["passed"] and "app_not_ready" not in result, result
    assert _down(web)


def test_r9_a_program_that_never_gets_ready_within_the_checks_time_is_a_timeout(tree):
    quiet = Program("web", _cmd(sys.executable, "-c", "import time; time.sleep(60)"),
                    f"http://127.0.0.1:{_port()}/", "", 600)
    result = run_check(_ask(tree), tree, Settings(timeout=2), app=[quiet])
    assert result["timed_out"] and "app_not_ready" not in result and not (tree / "answers.json").exists()


# --- sandboxed -----------------------------------------------------------------------------------------------------

def _boxed() -> sandbox.Sandbox:
    return sandbox.Sandbox("require", [])


@SANDBOXED
def test_r9_sandboxed_the_app_runs_in_the_checks_sandbox_and_the_command_reaches_it(tree):
    web = _program(tree, "web", "apps/web", port=5173)
    result = run_check(_ask(tree, web.ready, _base(web) + "/where"), tree, sandbox=_boxed(), app=[web])
    assert result["passed"] and result["sandbox"] == "on" and result["app"] == ["web"], result
    assert _answers(tree) == {web.ready: "ok", _base(web) + "/where": "web"}
    assert launcher.answer(web.ready, timeout=1) is not None  # nothing was ever listening out here


@SANDBOXED
def test_r9_sandboxed_the_app_cant_see_the_held_out_tests_that_the_command_reads(tree, box):
    (box / "test_secret.py").write_text("EXPECTED = 4217\n")
    web = _program(tree, "web", port=5173)
    reads = _cmd(sys.executable, tree / "ask.py", tree / "answers.json", 0, _base(web) + "/sees?" + box.as_posix())
    command = f"{reads} && {_cmd(sys.executable, '-c', 'import os, sys; print(os.listdir(sys.argv[1]))')} {{held_out}}"
    result = run_check(Check("acceptance", command), tree, sandbox=_boxed(), black_box=box, app=[web])
    assert result["passed"], result
    assert _answers(tree) == {_base(web) + "/sees?" + box.as_posix(): "PermissionError"}


@SANDBOXED
def test_r9_sandboxed_the_command_itself_still_reads_the_held_out_tests(tree, box):
    (box / "test_secret.py").write_text("EXPECTED = 4217\n")
    web = _program(tree, "web", port=5173)
    lists = _cmd(sys.executable, "-c", "import os, sys; sys.exit(os.listdir(sys.argv[1]) != ['test_secret.py'])")
    result = run_check(Check("acceptance", lists + " {held_out}"), tree, sandbox=_boxed(), black_box=box, app=[web])
    assert result["passed"], result


@SANDBOXED
def test_r9_sandboxed_a_program_that_ends_is_reported_the_same_way(tree):
    broken = Program("web", _cmd(sys.executable, "-c", "import sys; print('boom'); sys.exit(2)"),
                     "http://127.0.0.1:5173/", "", 30)
    result = run_check(_ask(tree), tree, sandbox=_boxed(), app=[broken])
    assert result["app_not_ready"] and result["sandbox"] == "on" and result["exit_code"] == launcher.NOT_READY
    assert result["output"].splitlines() == ["[its] app: web ended before it was ready (exit code 2)",
                                             "[its] app: what web printed:", "boom"]


@pytest.mark.skipif(os.name == "nt", reason="the command line is cmd.exe's there")
def test_r9_the_command_the_check_runs_is_the_launcher_under_the_gates_python(tree, tmp_path):
    from idea_to_scaffold.checks import launched
    env: dict[str, str] = {}
    command = launched("pnpm exec playwright test", [Program("web", "vite", "http://127.0.0.1:5173/", "apps/web", 5)],
                       tree, env, tmp_path, [])
    assert command == f"exec {sys.executable} -I {tmp_path / 'launcher.py'}"
    assert (tmp_path / "launcher.py").read_text() == Path(launcher.__file__).read_text()
    assert json.loads(env["ITS_APP"]) == {
        "programs": [{"name": "web", "command": "vite", "cwd": str(tree / "apps/web"),
                      "ready": "http://127.0.0.1:5173/", "wait": 5}],
        "command": "pnpm exec playwright test", "wrap": None}


def test_r9_with_folders_to_hide_the_launcher_is_given_the_nested_sandbox(tree, tmp_path, box):
    from idea_to_scaffold.checks import launched
    env: dict[str, str] = {}
    launched("true", [Program("web", "vite", "http://127.0.0.1:5173/")], tree, env, tmp_path, [box])
    asked = json.loads(env["ITS_APP"])
    assert asked["wrap"] == sandbox.prefix([box], nested=True)
    assert asked["programs"][0]["cwd"] == str(tree) and asked["programs"][0]["wait"] == 60.0


@pytest.mark.skipif(os.name == "nt", reason="the command line is cmd.exe's there")
def test_r9_a_launcher_in_a_folder_with_a_space_is_quoted_for_the_shell_and_runs(tree, tmp_path):
    import shlex

    from idea_to_scaffold.checks import launched
    folder = tmp_path / "its app"
    folder.mkdir()
    env: dict[str, str] = {}
    command = launched("exit 7", [Program("web", "true", "http://127.0.0.1:5173/")], tree, env, folder, [])
    assert command == "exec " + shlex.join([sys.executable, "-I", str(folder / "launcher.py")]) and "'" in command
