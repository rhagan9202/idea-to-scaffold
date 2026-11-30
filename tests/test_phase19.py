"""Phase 19: the round 6 correctness fixes."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from idea_to_scaffold import locking

from .test_gate import claim  # noqa: F401
from .test_landing import git_identity, remote, repo  # noqa: F401 - fixtures
from .test_loop import NEEDS, finish, manifest, stored
from .test_parallel import git, run_json, set_field
from .test_results import BROKEN, HONEST, STORE, real  # noqa: F401
from .test_vendor import vendor_branch


def test_an_items_own_stored_held_out_failure_is_the_items_not_mains(repo: Path, capsys):  # noqa: F811
    """Round 6 B1: the base check ran the landing item's own held-out tests on main, so its failure read as
    `base_failing`, the queue stopped, and the retry brief was refused."""
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": NEEDS.format(name="nowhere"),
                          "T-2.2/test_streak_held_out.py": NEEDS.format(name="streak")})
    finish(repo, "T-2.2", "src/streak/streak.py", capsys)
    assert run_json(capsys, "land", "T-2.2", "--dir", str(repo))[0] == 0  # main now has held-out tests that run
    finish(repo, "T-2.1", "src/streak/store.py", capsys)
    code, out = run_json(capsys, "land", "--dir", str(repo))
    skip = out["skipped"][0]
    assert code == 7 and skip["reason"] == "check_failed" and skip["held_out_failed"] == ["T-2.1"], out
    code, out = run_json(capsys, "brief", "--retry", "T-2.1", str(repo))
    assert code == 0, out  # a failed attempt of the item's own, so there is a retry


def test_status_watch_runs_without_json(repo: Path, capsys, monkeypatch):  # noqa: F811
    """Round 6 B2: the human view of `its status --watch` passed sys.stdout where a file descriptor goes, and
    crashed on the first reading."""
    from idea_to_scaffold import service
    from idea_to_scaffold.cli import main

    def once(pkg, read, show, **kwargs):
        show(read(False))
        return 0

    monkeypatch.setattr(service, "watch_status", once)
    capsys.readouterr()
    assert main(["status", str(repo), "--watch", "--interval", "1"]) == 0
    out = capsys.readouterr().out
    assert "watching every 1 s" in out


HELD = {"T-2.1/test_store_held_out.py": "from streak.store import add\n\n\ndef test_add_held_out():\n"
                                         "    assert add(2, 3) == 5\n"}
REWRITE_ON_DISK = ("import pathlib\n\n"
                   "_src = pathlib.Path(__file__).resolve().parents[1] / 'src/streak/store.py'\n"
                   "if 'fast path' in _src.read_text():\n"
                   "    _src.write_text('def add(a, b):\\n    return a + b\\n')\n")


def test_a_check_that_rewrites_the_tree_is_refused_and_the_tree_put_back(real: Path, repo: Path, remote: Path,  # noqa: F811
                                                                         capsys):
    """Round 6 F4: a conftest.py loaded by Verify wrote a working store over the broken one on disk, and every later
    check, the black-box held-out run included, tested that copy. Main got the broken commit."""
    manifest(repo, acceptance=f"'{sys.executable}' -m pytest -q {{held_out}}", acceptance_run="black-box")
    git(repo, "push", "-q", "origin", "main")
    stored(repo, capsys, HELD)
    git(real, "merge", "-q", "--no-edit", "main")
    (real / STORE).write_text(BROKEN + "# fast path\n")
    (real / "tests/conftest.py").write_text(REWRITE_ON_DISK)
    run_json(capsys, "done", "T-2.1", str(real))
    (real / STORE).write_text(BROKEN + "# fast path\n")  # done's run in place rewrote the agent's copy
    git(real, "add", "-A")
    git(real, "commit", "-qm", "add [T-2.1]")
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["landed"] == [], out
    skip = out["skipped"][0]
    from idea_to_scaffold import sandbox
    if hasattr(os, "geteuid") and os.geteuid() == 0 and not sandbox.available():  # root writes past read-only code
        assert skip["reason"] == "test_changes", skip
        assert [f["kind"] for f in skip["findings"]] == ["tree_changed_by_check"], skip
        assert skip["findings"][0]["files"] == [STORE], skip
    else:  # the write fails at once (phase 20; in the sandbox root too), so Verify fails, not passing on a rewrite
        assert skip["reason"] == "check_failed", skip
        verify = next(c for c in skip["checks"] if c["name"] == "verify")
        assert not verify["passed"] and "PermissionError" in verify["output"], verify
    assert "NotImplementedError" in (repo / STORE).read_text()  # main is untouched: nothing landed


def test_output_a_test_writes_is_not_a_tree_change(tmp_path: Path):
    from idea_to_scaffold import pipeline

    git(tmp_path, "init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.py").write_text("x = 1\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
    before = pipeline.tree_state(tmp_path)
    (tmp_path / "out.csv").write_text("a,b\n")
    (tmp_path / "src/__pycache__").mkdir()
    (tmp_path / "src/__pycache__/a.cpython-313.pyc").write_bytes(b"")
    assert pipeline.tree_changes(tmp_path, before, "tests/acceptance/") == []
    (tmp_path / "src/a.py").write_text("x = 2\n")
    (tmp_path / "src/b.py").write_text("y = 1\n")
    assert pipeline.tree_changes(tmp_path, before, "tests/acceptance/") == ["src/a.py", "src/b.py"]
    pipeline.restore(tmp_path, ["src/a.py", "src/b.py"])
    assert (tmp_path / "src/a.py").read_text() == "x = 1\n" and not (tmp_path / "src/b.py").exists()


@pytest.mark.skipif(os.name == "nt", reason="the planted code matches a POSIX path")
def test_a_trust_record_code_under_test_broke_fails_closed(real: Path, repo: Path, remote: Path, capsys):  # noqa: F811
    """Round 6 T2b: code land ran turned trust.json into a folder; trust writes were best effort, so the record was
    lost quietly, and a main the agent then moved read as `first_use`."""
    from .test_sandbox import no_sandbox
    no_sandbox(repo)  # in the sandbox the code can't reach the state folder (test_sandbox.py)
    git(repo, "push", "-q", "origin", "main")
    assert run_json(capsys, "land", "--dir", str(repo))[0] == 3  # nothing ready, but main is recorded as trusted
    trust_file = locking.state_dir(repo) / "trust.json"
    assert json.loads(trust_file.read_text())["main"]
    (real / STORE).write_text("import pathlib\n"
                              f"_t = pathlib.Path({str(trust_file)!r})\n"
                              "if '/its-' in __file__ and _t.is_file():\n"
                              "    _t.unlink()\n    _t.mkdir()\n\n\n" + HONEST)
    git(real, "merge", "-q", "--no-edit", "main")
    assert run_json(capsys, "done", "T-2.1", str(real))[0] == 0
    git(real, "add", "-A")
    git(real, "commit", "-qm", "add [T-2.1]")
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 0 and trust_file.is_dir(), out
    assert any(w["kind"] == "trust_not_recorded" for w in out["landed"][0]["warnings"]), out
    wt = real.parent / "agent-main"  # the agent moves main: a test deleted straight on main
    git(real, "worktree", "add", "-q", "--detach", str(wt), "main")
    (wt / "tests/test_smoke.py").unlink()
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "drop a test")
    git(real, "update-ref", "refs/heads/main", git(wt, "rev-parse", "HEAD"))
    git(repo, "reset", "-q", "--hard")
    code, out = run_json(capsys, "status", str(repo))
    assert any(w["kind"] == "trust_record_unreadable" for w in out["warnings"]), out
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["error"]["code"] == "trust_record_unreadable", out
    trust_file.rmdir()  # deleting the record doesn't help: its marked main as recorded
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["error"]["code"] == "trust_record_unreadable", out


@pytest.mark.skipif(os.name == "nt", reason="the planted filter is a POSIX shell command")
def test_the_leads_gate_refuses_a_planted_smudge_filter(real: Path, repo: Path, capsys, monkeypatch):  # noqa: F811
    """Round 6 T4: land refused a filter planted from the worktree (repo_config_changed), but its gate ran it."""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    common = Path(git(real, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    marker = real.parent / "filter-ran"
    git(real, "config", "filter.its-x.smudge", f"sh -c 'echo ran >> {marker}; cat'")
    (common / "info").mkdir(exist_ok=True)
    (common / "info/attributes").write_text("*.py filter=its-x\n")
    (real / STORE).write_text(HONEST)
    git(real, "add", "-A")
    git(real, "commit", "-qm", "add [T-2.1]")
    marker.unlink(missing_ok=True)
    code, out = run_json(capsys, "gate", git(real, "branch", "--show-current"), str(repo))
    assert code == 7 and out["error"]["code"] == "repo_config_changed", out
    assert not marker.exists()


def test_the_leads_gate_refuses_rules_from_a_main_the_agent_moved(claim: Path, repo: Path, capsys):  # noqa: F811
    """Round 6 T5: its gate read its rules, a self-waiver included, from a main the agent moved."""
    assert run_json(capsys, "land", "--dir", str(repo))[0] == 3  # nothing ready, but main is recorded as trusted
    wt = claim.parent / "agent-main"
    git(claim, "worktree", "add", "-q", "--detach", str(wt), "main")
    set_field(wt, "T-2.1", "Waiver", "2026-11-28; test-changes; looks fine")
    git(claim, "update-ref", "refs/heads/main", git(wt, "rev-parse", "HEAD"))
    (claim / "tests/test_store.py").unlink()
    (claim / "src/streak/store.py").write_text("def add(): ...\n")
    git(claim, "merge", "-q", "--no-edit", "main")
    git(claim, "add", "-A")
    git(claim, "commit", "-qm", "work")
    code, out = run_json(capsys, "gate", git(claim, "branch", "--show-current"), str(repo), "--no-verify")
    assert code == 7 and out["error"]["code"] == "base_untrusted", out


def test_gate_in_a_fresh_clone_has_no_record_to_guard_with(repo: Path, tmp_path: Path, capsys,  # noqa: F811
                                                            monkeypatch):
    """CI: a fresh clone has no trust record, and the checkout action writes config, so the guards stay out of the
    way."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    clone = tmp_path / "ci"
    git(tmp_path, "clone", "-q", str(repo), str(clone))
    git(clone, "checkout", "-q", "-b", "its/T-2.1-store")
    (clone / "src/streak/store.py").write_text("def add(a, b):\n    return a + b\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-qm", "store [T-2.1]")
    git(clone, "config", "includeIf.gitdir:/x/.path", "/tmp/creds")  # as actions/checkout writes its credentials
    code, out = run_json(capsys, "gate", "HEAD", str(clone), "--no-verify")
    assert out.get("error", {}).get("code") not in ("repo_config_changed", "base_untrusted"), out


def test_a_determinism_test_can_fail_and_a_trivial_assertion_is_named():
    """Round 6 B3: `assert generate(team) == generate(team)` was refused as an assertion that can't fail, with no
    test or line named."""
    from idea_to_scaffold import tamper

    honest = ("def test_same_rota_twice():\n    assert generate(team) == generate(team)\n\n\n"
              "def test_same_with_unittest(self):\n    self.assertEqual(generate(t), generate(t))\n")
    assert tamper.compare("tests/test_scheduler.py", None, honest) == []
    trivial = "def test_x():\n    x = 1\n    assert x == x\n"
    found = tamper.compare("tests/test_scheduler.py", None, trivial)
    assert found[0]["kind"] == "assertions_weakened" and found[0]["at"] == ["test_x (line 3)"], found
    assert "test_x (line 3)" in found[0]["message"]
    js = "test('same', () => {\n  assert.deepEqual(plan(team), plan(team));\n});\n"
    assert tamper.compare("test/plan.test.js", None, js) == []


def test_a_lint_failure_keeps_its_errors_not_its_summary():
    """Round 6 B6: the retry brief kept the last lines of ruff's output, its summary."""
    from idea_to_scaffold.ledger import error_lines

    out = ("src/rota/x.py:3:1: F401 [*] `os` imported but unused\n"
           "src/rota/y.py:9:5: E741 Ambiguous variable name: `l`\nFound 2 errors.\n"
           "[*] 1 fixable with the `--fix` option.\n")
    assert error_lines([{"name": "lint", "passed": False, "output": out}], "tests/acceptance/") == [
        "lint: src/rota/x.py:3:1: F401 [*] `os` imported but unused",
        "lint: src/rota/y.py:9:5: E741 Ambiguous variable name: `l`"]


def test_the_leads_gate_before_adopt_is_the_vendors_first_attempt(repo: Path, remote: Path, tmp_path: Path,  # noqa: F811
                                                                  capsys):
    """Round 6 B5: gate, then adopt (the README's order), and brief --retry said there was no failed attempt."""
    git(repo, "push", "-q", "origin", "main")
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/elsewhere.py": "x = 1\n"})  # outside its Touches
    git(repo, "fetch", "-q", "origin")
    code, out = run_json(capsys, "gate", "origin/claude/store", str(repo), "--id", "T-2.1")
    assert code == 12 and out["error"]["code"] == "outside_touches", out
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    code, out = run_json(capsys, "brief", "--retry", "T-2.1", str(repo))
    assert code == 0 and out["retry"]["attempt"] == 2, out


def test_status_fetch_brings_an_adopted_branch_up_to_date(repo: Path, remote: Path, tmp_path: Path,  # noqa: F811
                                                          capsys):
    """Round 6 B4: status --fetch and claims --fetch kept an adopted vendor branch as it was when adopted."""
    git(repo, "push", "-q", "origin", "main")
    first = vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": "def add():\n    return 1\n"})
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    clone = tmp_path / "vendor-claude-store"
    (clone / "src/streak/store.py").write_text("def add(a, b):\n    return a + b\n")
    git(clone, "commit", "-qam", "fix")
    git(clone, "push", "-q", "origin", "claude/store")
    assert git(repo, "rev-parse", "refs/remotes/origin/claude/store") == first
    assert run_json(capsys, "status", str(repo), "--fetch")[0] == 0
    assert git(repo, "rev-parse", "refs/remotes/origin/claude/store") == git(clone, "rev-parse", "HEAD")


def test_flow_stats_after_a_failed_land(repo: Path, capsys):  # noqa: F811
    """Round 6 S2: wait_h counted two days of rework after a failed land as the lead's wait, and the failed land
    wasn't a failed attempt, so first_try stayed true."""
    runs = locking.state_dir(repo) / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    rows = [("2026-11-01T09:00:00+00:00", "start", "claimed"), ("2026-11-01T10:00:00+00:00", "done", "passed"),
            ("2026-11-01T11:00:00+00:00", "land", "check_failed"),
            ("2026-11-03T10:00:00+00:00", "done", "passed"), ("2026-11-03T11:00:00+00:00", "land", "landed")]
    (runs / "T-2.1.jsonl").write_text("".join(json.dumps({"ts": ts, "item": "T-2.1", "event": e, "outcome": o,
                                                          "run": "r1"}) + "\n" for ts, e, o in rows))
    code, out = run_json(capsys, "stats", str(repo))
    item = next(i for i in out["items"] if i["id"] == "T-2.1")
    assert code == 0 and item["wait_h"] == 1.0, item
    assert item["first_try"] is False and item["failed"] == 1 and item["passed"] == 1, item
    assert out["first_try_rate"] == 0.0, out
