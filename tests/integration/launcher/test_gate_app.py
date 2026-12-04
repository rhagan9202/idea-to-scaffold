"""`gate.app` from package.yaml to a gate run (R9): the setting is read and checked, only the held-out check gets
the app, and `its land` and `its gate` run the stored tests against it."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from idea_to_scaffold import heldout, launcher, pipeline
from idea_to_scaffold.apps import Program
from idea_to_scaffold.checks import Check
from idea_to_scaffold.cli import main
from idea_to_scaffold.gate import Policy

from ...test_landing import git_identity, remote, repo  # noqa: F401 - fixtures
from ...test_loop import manifest, stored
from ...test_parallel import git, run_json
from ...test_vendor import vendor_branch

WEB = {"command": "pnpm exec vite --port 5173 --strictPort", "folder": "apps/web", "ready": "http://127.0.0.1:5173/"}
API = {"command": "uv run python -m app", "folder": "apps/api", "ready": "http://127.0.0.1:8000/health", "wait": 90}


# --- the setting ---------------------------------------------------------------------------------------------------

def test_r9_the_gates_settings_carry_the_app_in_the_order_written():
    policy = Policy.of({"gate": {"app": {"api": API, "web": WEB}}}, "test")
    assert policy.app == (Program("api", API["command"], API["ready"], "apps/api", 90.0),
                          Program("web", WEB["command"], WEB["ready"], "apps/web", 60.0))


@pytest.mark.parametrize("manifest_", [{}, {"gate": {}}, {"gate": {"app": None}}, {"gate": {"app": {}}}])
def test_r9_without_the_setting_there_is_no_app(manifest_):
    assert Policy.of(manifest_, "test").app == ()


@pytest.mark.parametrize("app", ["vite", ["vite"], {"web": {**WEB, "ready": "http://example.com:80/"}},
                                 {"api": API, "web": {"command": "vite"}}])
def test_r9_an_app_that_isnt_well_formed_starts_nothing(app):
    assert Policy.of({"gate": {"app": app}}, "test").app == ()


def test_r9_only_the_held_out_check_gets_the_app():
    policy = Policy.of({"gate": {"app": {"web": WEB}}}, "test")
    assert pipeline.app_for(policy, Check("acceptance", "pnpm exec playwright test")) == policy.app != ()
    for name in ("test", "lint", "typecheck", "setup", "migrate", "web:test", "web:acceptance", "acceptance:web"):
        assert pipeline.app_for(policy, Check(name, "pnpm exec playwright test")) == ()
    assert pipeline.app_for(Policy.of({}, "test"), Check("acceptance", "x")) == ()


# --- its validate --------------------------------------------------------------------------------------------------

def _validate(capsys, plan: Path, gate: str) -> tuple[int, dict]:
    path = plan / "package.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n" + gate, encoding="utf-8")
    capsys.readouterr()
    code = main(["validate", str(plan), "--json"])
    return code, json.loads(capsys.readouterr().out)


def test_r9_validate_accepts_a_well_formed_app(plan, capsys):
    code, report = _validate(capsys, plan, "gate:\n  app:\n    api: " + json.dumps(API) + "\n    web: "
                             + json.dumps(WEB) + "\n")
    assert code == 0 and not [e for e in report["errors"] + report["warnings"] if "gate.app" in e]


@pytest.mark.parametrize("gate, problems", [
    ("gate:\n  app: vite\n", ["package.yaml: gate.app must be a mapping of programs (name: {command, folder, ready, "
                              "wait}), not str"]),
    ("gate:\n  app:\n    web: {command: vite}\n",
     ["package.yaml: gate.app.web.ready is required: the address that answers once the program is ready, such as "
      "http://127.0.0.1:8000/health"]),
    ("gate:\n  app:\n    web: {command: vite, ready: 'http://example.com:5173/', folder: ../web, port: 5173}\n",
     ["package.yaml: gate.app.web.port isn't a setting (command, folder, ready, wait)",
      "package.yaml: gate.app.web.ready 'http://example.com:5173/' must be on this machine (127.0.0.1 or localhost): "
      "the program runs in the check's sandbox"]),
    ("gate:\n  app:\n    api: {ready: 'http://127.0.0.1:8000/', wait: 0}\n    web: {command: vite, ready: "
     "'http://localhost/'}\n",
     ["package.yaml: gate.app.api.command is required: what starts the program",
      "package.yaml: gate.app.api.wait must be from 1 to 600 seconds, not 0",
      "package.yaml: gate.app.web.ready 'http://localhost/' must name the port"]),
])
def test_r9_validate_fails_on_an_app_that_isnt_well_formed_naming_each_problem(plan, capsys, gate, problems):
    code, report = _validate(capsys, plan, gate)
    assert code != 0
    for problem in problems:
        assert problem in report["errors"], report["errors"]
    assert len([e for e in report["errors"] if "gate.app" in e]) == len(problems) + ("../web" in gate)


@pytest.mark.parametrize("gate", ["", "gate: 5\n", "gate:\n  timeout: 60\n"])
def test_r9_validate_says_nothing_about_an_app_when_none_is_asked_for(plan, capsys, gate):
    code, report = _validate(capsys, plan, gate)
    assert code == 0 and not [e for e in report["errors"] + report["warnings"] if "gate.app" in e]


# --- a gate run ----------------------------------------------------------------------------------------------------

# The app, as the item's code: it serves one page. And the app as a broken branch leaves it.
APP = ("import http.server, socketserver, sys\n"
       "class H(http.server.BaseHTTPRequestHandler):\n"
       "    def log_message(self, *a): pass\n"
       "    def do_GET(self):\n"
       "        body = b'{page}'\n"
       "        self.send_response(200); self.send_header('Content-Length', str(len(body))); self.end_headers()\n"
       "        self.wfile.write(body)\n"
       "def add(a, b): return a + b\n"
       "if __name__ == '__main__':\n"
       "    socketserver.ThreadingTCPServer.allow_reuse_address = True\n"
       "    socketserver.ThreadingTCPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n")
BROKEN = "import sys\nif __name__ == '__main__':\n    print('cannot import the routes'); sys.exit(3)\n"
HELD_OUT = ("import urllib.request as u\n\ndef test_the_page_greets():\n"
            "    page = u.build_opener(u.ProxyHandler({{}})).open('http://127.0.0.1:{port}/', timeout=10).read()\n"
            "    assert page == b'Welcome back, Ada'\n")


def _port() -> int:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return free.getsockname()[1]


@pytest.fixture
def with_app(repo: Path, remote: Path, capsys) -> int:  # noqa: F811
    """`repo`, whose held-out test for T-2.1 asks a page of the app that `gate.app` starts from the item's code.
    Returns the port."""
    port = _port()
    python = [sys.executable, "-m", "pytest", "-q"]
    command = (f"'{sys.executable}' -m pytest -q {{held_out}}" if os.name != "nt"
               else subprocess.list2cmdline(python) + " {held_out}")
    app = {"web": {"command": subprocess.list2cmdline([sys.executable, "store.py", str(port)]),
                   "folder": "src/streak", "ready": f"http://127.0.0.1:{port}/", "wait": 30}}
    manifest(repo, acceptance=command, acceptance_run="black-box", app=app)
    git(repo, "push", "-q", "origin", "main")
    stored(repo, capsys, {"T-2.1/test_page_held_out.py": HELD_OUT.format(port=port)})
    return port


def _land(repo: Path, remote: Path, tmp_path: Path, capsys, code: str) -> tuple[int, dict]:  # noqa: F811
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": code}, message="feat: store [T-2.1]")
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    return run_json(capsys, "land", "--dir", str(repo))


def test_r9_land_runs_the_held_out_tests_against_the_app_it_started(repo, remote, with_app, tmp_path, capsys):  # noqa: F811
    code, out = _land(repo, remote, tmp_path, capsys, APP.format(page="Welcome back, Ada"))
    assert code == 0 and out["landed"], out
    checks = {c["name"]: c for c in out["landed"][0]["checks"]}
    assert checks["acceptance"]["passed"] and checks["acceptance"]["app"] == ["web"], checks["acceptance"]
    assert checks["acceptance"]["results"]["tests"] == 1
    assert [name for name, check in checks.items() if "app" in check] == ["acceptance"]  # and no other check
    assert launcher.answer(f"http://127.0.0.1:{with_app}/", timeout=1) is not None  # it was stopped


def test_r9_land_refuses_code_whose_page_is_wrong(repo, remote, with_app, tmp_path, capsys):  # noqa: F811
    code, out = _land(repo, remote, tmp_path, capsys, APP.format(page="Hello"))
    assert code == 7 and out["skipped"][0]["held_out_failed"] == ["T-2.1"], out
    failed = next(c for c in out["skipped"][0]["checks"] if c["name"] == "acceptance")
    assert failed["app"] == ["web"] and "app_not_ready" not in failed
    assert failed["results"]["failed_tests"] == ["tests/acceptance/T-2.1/test_page_held_out.py::test_the_page_greets"]


def test_r9_land_refuses_code_whose_app_doesnt_start_and_tells_the_lead_why(repo, remote, with_app, tmp_path,  # noqa: F811
                                                                           capsys):
    code, out = _land(repo, remote, tmp_path, capsys, BROKEN)
    assert code == 7 and not out["landed"], out
    failed = next(c for c in out["skipped"][0]["checks"] if c["name"] == "acceptance")
    assert failed["app_not_ready"] and failed["exit_code"] == launcher.NOT_READY and not failed["passed"]
    assert failed["output"].splitlines()[:3] == ["[its] app: web ended before it was ready (exit code 3)",
                                                 "[its] app: what web printed:", "cannot import the routes"]


def test_r9_in_ci_an_app_that_doesnt_start_is_said_without_what_it_printed(repo, remote, with_app, tmp_path,  # noqa: F811
                                                                          capsys):
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": BROKEN}, message="feat: store [T-2.1]")
    ci = tmp_path / "ci"
    git(tmp_path, "clone", "-q", str(remote), str(ci))
    git(ci, "switch", "-q", "claude/store")
    git(ci, "fetch", "-q", "origin", f"+{heldout.STORE_REF}:{heldout.STORE_REF}")
    code, out = run_json(capsys, "gate", "HEAD", str(ci), "--base", "origin/main")
    failed = next(c for c in out["checks"] if c["name"] == "acceptance")
    assert code != 0 and failed["app_not_ready"] and failed["held_out_hidden"], out
    assert failed["output"].startswith("[its] the app (web) never got ready, so no held-out test ran.")
    assert "cannot import the routes" not in json.dumps(out)
    code, out = run_json(capsys, "gate", "HEAD", str(ci), "--base", "origin/main", "--show-held-out")
    shown = next(c for c in out["checks"] if c["name"] == "acceptance")
    assert "held_out_hidden" not in shown and "cannot import the routes" in shown["output"]


# --- the app's components are set up ----------------------------------------------------------------------------------

def _logs(log: Path, who: str) -> str:
    code = (f"import pathlib; f = pathlib.Path({str(log)!r}); "
            f"f.write_text((f.read_text() if f.exists() else '') + {who!r} + chr(10))")
    return subprocess.list2cmdline([sys.executable, "-c", code])


@pytest.fixture
def components(repo: Path, remote: Path, with_app: int, tmp_path: Path) -> Path:  # noqa: F811
    """`with_app`, with two components whose setups write their names to a log: `web` in the folder the app runs
    in, `api` beside it. Returns the log."""
    log = tmp_path / "setups.log"
    path = repo / "docs/planning/package.yaml"
    path.write_text(path.read_text() + "\ncomponents:\n" + "".join(
        f"  {name}:\n    path: {folder}\n    language: python\n    commands:\n"
        f"      setup: {json.dumps(_logs(log, name))}\n      test: \"true\"\n"
        for name, folder in (("web", "src/streak"), ("api", "apps/api"))))
    (repo / "apps/api").mkdir(parents=True)
    (repo / "apps/api/keep.txt").write_text("x\n")
    (repo / "src/streak/store.py").write_text(APP.format(page="Welcome back, Ada"))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "components, and the app on main")
    git(repo, "push", "-q", "origin", "main")
    return log


def _ran(log: Path) -> list[str]:
    return log.read_text().split() if log.exists() else []


def test_r9_the_apps_component_is_set_up_though_the_branch_touched_another(repo, remote, components, tmp_path,  # noqa: F811
                                                                          capsys):
    from ...test_parallel import set_field
    set_field(repo, "T-2.1", "Touches", "`apps/api/**`")
    set_field(repo, "T-2.1", "Components", "api")
    git(repo, "push", "-q", "origin", "main")
    vendor_branch(remote, tmp_path, "claude/store", {"apps/api/app.py": "x = 1\n"}, message="feat: api [T-2.1]")
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 0 and out["landed"], out
    landed = out["landed"][0]
    assert next(c for c in landed["checks"] if c["name"] == "acceptance")["app"] == ["web"]
    assert sorted(set(_ran(components))) == ["api", "web"]  # and the app's component was set up all the same


def test_r9_without_an_app_only_the_touched_components_are_set_up(repo, remote, components, tmp_path, capsys):  # noqa: F811
    from ...test_parallel import set_field
    path = repo / "docs/planning/package.yaml"
    text = path.read_text()
    line = next(ln for ln in text.splitlines() if ln.startswith("  app: "))
    path.write_text(text.replace(line + "\n", ""))
    git(repo, "commit", "-qam", "no app")
    set_field(repo, "T-2.1", "Touches", "`apps/api/**`")
    set_field(repo, "T-2.1", "Components", "api")
    git(repo, "push", "-q", "origin", "main")
    vendor_branch(remote, tmp_path, "claude/store", {"apps/api/app.py": "x = 1\n"}, message="feat: api [T-2.1]")
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert sorted(set(_ran(components))) == ["api"], out
