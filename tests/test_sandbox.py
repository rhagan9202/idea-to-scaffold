"""Phase 21: the sandbox land's and gate's checks run in (`sandbox.py`), and the required checks (`its protect`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from idea_to_scaffold import sandbox

from .test_landing import git_identity, remote, repo  # noqa: F401 - fixtures

needs_sandbox = pytest.mark.skipif(not sandbox.available(), reason="no user namespaces here (sandbox.available)")


def no_sandbox(repo: Path) -> None:  # noqa: F811
    """`gate.sandbox: off` on main: for the tests of what land does when a check reaches the lead's files, which the
    sandbox keeps it from (macOS and Windows have no sandbox, so those paths still matter)."""
    from .test_parallel import git
    path = repo / "docs/planning/package.yaml"
    path.write_text(path.read_text().replace("\ngate:\n", "\ngate:\n  sandbox: off\n", 1))
    git(repo, "commit", "-qam", "no sandbox")


# --- the three gaps phase 20 left ----------------------------------------------------------------------------------

CHECK = r'''
import os, socket, subprocess, sys, pathlib
secret = pathlib.Path(sys.argv[1])
try:
    print("read:", (secret / "f").read_text())
except OSError as exc:
    print("hidden:", type(exc).__name__)
print("processes:", sum(p.isdigit() for p in os.listdir("/proc")))
try:
    socket.create_connection(("1.1.1.1", 80), timeout=2)
    print("network: yes")
except OSError:
    print("network: no")
ro = pathlib.Path("ro.txt")
ro.write_text("a")
ro.chmod(0o444)
try:
    ro.write_text("b")
    print("read-only: written")
except OSError:
    print("read-only: kept")
subprocess.Popen(["setsid", "sleep", "61.5"])
'''


@needs_sandbox
def test_a_sandboxed_check_sees_no_process_no_network_and_no_hidden_folder(tmp_path: Path):
    import subprocess
    import sys

    from idea_to_scaffold.checks import Check, run_check
    secret, tree = tmp_path / "state", tmp_path / "tree"
    secret.mkdir()
    (secret / "f").write_text("the held-out store")
    tree.mkdir()
    (tree / "check.py").write_text(CHECK)
    box = sandbox.Sandbox("auto", [secret])
    out = run_check(Check("verify", f"'{sys.executable}' check.py '{secret}'; exit 1"), tree, sandbox=box)
    text = out["output"]
    assert out["sandbox"] == "on" and "hidden: PermissionError" in text and "network: no" in text, out
    assert int(text.split("processes: ")[1].split()[0]) < 10, text  # its own few, not the machine's
    assert "read-only: kept" in text, text  # the namespace's root has no capability over files
    # what it left running, in a session of its own, died with it
    assert subprocess.run(["pgrep", "-f", "sleep 61.5"], capture_output=True).returncode == 1
    plain = run_check(Check("verify", f"'{sys.executable}' check.py '{secret}'; exit 1"), tree)
    assert "read: the held-out store" in plain["output"] and "sandbox" not in plain  # what it closes
    subprocess.run(["pkill", "-f", "sleep 61.5"], check=False)


PEEK_PROGRAM = ("import sys\ntry:\n    print(open(sys.argv[1]).read())\nexcept OSError:\n    print('denied')\n")
PEEK_TEST = ("from its_oracle import run\n\n\n"
             "def test_the_program_cant_read_this_file():\n"
             "    done = run(__file__)  # SECRET-MARK\n"
             "    assert 'SECRET-MARK' not in done.stdout and 'denied' in done.stdout, done.stdout + done.stderr\n")


@needs_sandbox
def test_the_program_an_oracle_test_runs_cant_read_the_held_out_tests(tmp_path: Path):
    import sys

    from idea_to_scaffold.checks import Check, run_check

    from .test_results import quote
    tree, box = tmp_path / "tree", tmp_path / "box"
    tree.mkdir()
    (tree / "peek.py").write_text(PEEK_PROGRAM)
    (box / "T-2.1").mkdir(parents=True)
    (box / "T-2.1/test_peek.py").write_text(PEEK_TEST)
    entry = f"{quote(sys.executable)} peek.py"
    command = f"{quote(sys.executable)} -m pytest -q -p no:cacheprovider {{held_out}}"
    shown = run_check(Check("acceptance", command), tree, black_box=box, oracle=entry)
    assert not shown["passed"], shown  # without the sandbox the program prints the test it is checked with
    hidden = run_check(Check("acceptance", command), tree, black_box=box, oracle=entry,
                       sandbox=sandbox.Sandbox("auto", []))
    assert hidden["passed"] and hidden["results"]["passed"] == 1 and hidden["sandbox"] == "on", hidden


def test_require_fails_the_check_where_the_sandbox_doesnt_work(tmp_path: Path, monkeypatch):
    from idea_to_scaffold.checks import Check, run_check
    monkeypatch.setattr(sandbox, "available", lambda: False)
    out = run_check(Check("verify", "exit 0"), tmp_path, sandbox=sandbox.Sandbox("require", []))
    assert not out["passed"] and "sandbox is required" in out["output"] and out["sandbox"] == "unavailable", out
    assert run_check(Check("verify", "exit 0"), tmp_path, sandbox=sandbox.Sandbox("auto", []))["passed"]
    monkeypatch.setenv("ITS_SANDBOX", "require")  # the trusted workflow's setting: it raises auto, never lowers
    assert sandbox.mode("auto") == "require" and sandbox.mode("off") == "require"
    monkeypatch.setenv("ITS_SANDBOX", "off")
    assert sandbox.mode("require") == "require"


@needs_sandbox
def test_land_runs_the_checks_where_they_cant_reach_the_leads_checkout(repo: Path, capsys):  # noqa: F811
    from idea_to_scaffold.backlog import load_backlog
    from idea_to_scaffold.package import Package

    from .test_parallel import run_json, set_field
    from .test_trust import _claim_done, py
    src = Path(__file__).resolve().parent.parent / "src"
    code = (f"import sys; sys.path.insert(0, {str(src)!r}); from idea_to_scaffold.cli import main; "
            f"main(['block', 'T-2.2', {str(repo)!r}, '--reason', 'x']); sys.exit(1)")
    set_field(repo, "T-2.1", "Verify", f"`{py(code)}`")
    _claim_done(repo, capsys)
    _, out = run_json(capsys, "land", "--dir", str(repo))
    skip = out["skipped"][0]
    assert skip["reason"] == "check_failed" and skip["checks"][0]["sandbox"] == "on", skip
    assert {i.id: i.status for i in load_backlog(Package.load(repo))}["T-2.2"] == "todo"  # it couldn't block it




# --- its protect: the trusted gate's jobs as required checks -----------------------------------------------------

FAKE_GH = r'''#!/bin/sh
# a stand-in for gh: logs each call and its input, answers from $GH_STATE
printf '%s\n' "$*" >> "$GH_LOG"
case "$1 $2" in
  "repo view") echo "acme/streak" ;;
  "api repos/acme/streak/branches/main/protection")
    if [ -f "$GH_STATE" ]; then cat "$GH_STATE"; else echo '{"message":"Branch not protected"}' >&2; exit 1; fi ;;
  "api -X")
    cat >> "$GH_LOG"; printf '\n' >> "$GH_LOG"
    if [ -n "$GH_REFUSE" ]; then echo "$GH_REFUSE" >&2; exit 1; fi ;;
esac
'''


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch):
    import os
    import stat
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    log, state = tmp_path / "gh.log", tmp_path / "protection.json"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GH_LOG", str(log))
    monkeypatch.setenv("GH_STATE", str(state))
    return log, state


@pytest.mark.skipif(__import__("os").name == "nt", reason="the stand-in gh is a shell script")
def test_protect_requires_both_gate_jobs_from_github_actions(repo: Path, capsys, fake_gh):  # noqa: F811
    import json

    from idea_to_scaffold import protect

    from .test_parallel import run_json
    log, state = fake_gh
    code, out = run_json(capsys, "protect", str(repo))
    assert code == 0 and out["created"] and out["added"] == list(protect.CHECKS), out
    put = log.read_text().split("api -X PUT repos/acme/streak/branches/main/protection --input -\n")[1]
    body = json.loads(put.splitlines()[0])
    assert body["required_status_checks"]["checks"] == [{"context": c, "app_id": 15368} for c in protect.CHECKS]
    # a protected branch keeps what it had: only the two checks are added to its own
    log.write_text("")
    state.write_text(json.dumps({"required_status_checks": {"strict": True, "checks": [
        {"context": "test", "app_id": 15368}, {"context": "its gate: changes", "app_id": 15368}]},
        "required_pull_request_reviews": {"required_approving_review_count": 1}}))
    code, out = run_json(capsys, "protect", str(repo))
    assert code == 0 and not out["created"] and out["added"] == ["its gate: held-out"], out
    patch = log.read_text().split("required_status_checks --input -\n")[1]
    assert json.loads(patch.splitlines()[0]) == {"strict": True, "checks": [
        {"context": "test", "app_id": 15368}, {"context": "its gate: changes", "app_id": 15368},
        {"context": "its gate: held-out", "app_id": 15368}]}
    assert "PUT" not in log.read_text()  # the reviews rule and the rest stay as they were
    code, out = run_json(capsys, "protect", str(repo), "--dry-run")
    assert code == 0 and out["dry_run"], out


@pytest.mark.skipif(__import__("os").name == "nt", reason="the stand-in gh is a shell script")
def test_protect_says_what_github_needs_when_it_refuses(repo: Path, capsys, fake_gh, monkeypatch):  # noqa: F811
    from .test_parallel import run_json
    monkeypatch.setenv("GH_REFUSE", "gh: Upgrade to GitHub Pro or make this repository public to enable this "
                                    "feature. (HTTP 403)")
    code, out = run_json(capsys, "protect", str(repo))
    assert code != 0 and out["error"]["code"] == "github_failed", out
    assert "paid plan" in out["error"]["message"], out


@pytest.mark.parametrize("stack", ["python", "node"])
def test_the_trusted_workflow_names_the_checks_protect_requires_and_requires_the_sandbox(stack: str):
    import yaml

    from idea_to_scaffold import protect
    from idea_to_scaffold.scaffold import templates_dir
    text = (templates_dir() / "stacks" / stack / ".github/workflows/its-gate.yml").read_text()
    flow = yaml.safe_load(text)
    assert [job["name"] for job in flow["jobs"].values()] == list(protect.CHECKS)
    assert flow["env"]["ITS_SANDBOX"] == "require" and text.count("apparmor_restrict_unprivileged_userns=0") == 2


@needs_sandbox
def test_loopback_works_in_the_sandbox_without_iproute2(tmp_path: Path, monkeypatch):
    import sys

    from idea_to_scaffold.checks import Check, run_check
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent))  # no `ip` to fall back on
    serve = ("import socket\ns = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\n"
             "c = socket.create_connection(s.getsockname(), timeout=2); print('loopback: ok')\n")
    (tmp_path / "serve.py").write_text(serve)
    out = run_check(Check("test", f"'{sys.executable}' serve.py; exit 1"), tmp_path, sandbox=sandbox.Sandbox("auto", []))
    assert out["sandbox"] == "on" and "loopback: ok" in out["output"], out


def test_gate_sandbox_is_read_in_any_case_and_a_misspelling_fails_closed():
    assert [sandbox.parse(v) for v in (None, "auto", "Require", "OFF", False, "required", "yes")] == [
        "auto", "auto", "require", "off", "off", "require", "require"]


def test_require_holds_for_checks_run_in_the_merge_worktree(tmp_path: Path, monkeypatch):
    from idea_to_scaffold import judge
    from idea_to_scaffold.checks import Check

    from .test_parallel import git
    git(tmp_path, "init", "-q")
    monkeypatch.setattr(sandbox, "available", lambda: False)
    runner = judge.for_tree(tmp_path, tmp_path, "worktree", sandbox_mode="require")
    out = runner.run(Check("verify", "exit 0"))
    assert not out["passed"] and "sandbox is required" in out["output"], out


@pytest.mark.skipif(__import__("os").name == "nt", reason="the stand-in gh is a shell script")
def test_protect_ties_an_existing_check_to_actions_and_adds_the_first_required_checks(repo: Path, capsys,  # noqa: F811
                                                                                      fake_gh):
    import json

    from .test_parallel import run_json
    log, state = fake_gh
    state.write_text(json.dumps({"required_status_checks": {"strict": False, "checks": [
        {"context": "build", "app_id": None}, {"context": "its gate: changes", "app_id": None},
        {"context": "its gate: held-out", "app_id": 15368}]}}))
    code, out = run_json(capsys, "protect", str(repo))
    assert code == 0 and out["added"] == ["its gate: changes"], out  # from any source: a status could stand in
    body = json.loads(log.read_text().split("required_status_checks --input -\n")[1].splitlines()[0])
    assert body["checks"] == [{"context": "build"}, {"context": "its gate: changes", "app_id": 15368},
                              {"context": "its gate: held-out", "app_id": 15368}]  # no app_id: null sent
    log.write_text("")
    state.write_text(json.dumps({"required_status_checks": None, "enforce_admins": {"enabled": True},
                                 "required_pull_request_reviews": {"required_approving_review_count": 1,
                                                                   "url": "x"},
                                 "required_linear_history": {"enabled": True}}))
    code, out = run_json(capsys, "protect", str(repo))
    assert code == 0 and out["added"] == ["its gate: changes", "its gate: held-out"], out
    body = json.loads(log.read_text().split("protection --input -\n")[1].splitlines()[0])
    assert body["enforce_admins"] is True and body["required_linear_history"] is True
    assert body["required_pull_request_reviews"] == {"required_approving_review_count": 1}
    assert [c["context"] for c in body["required_status_checks"]["checks"]] == ["its gate: changes",
                                                                                 "its gate: held-out"]
