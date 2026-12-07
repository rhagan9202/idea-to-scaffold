# ruff: noqa: F811 - pytest fixtures are imported, then named as parameters
"""A branch that changes a done item's files checks that item again (R20).

A later item often edits a file an earlier one owns. `its land` runs the earlier item's Verify on the merge and
refreshes its Verified mark. On a pull request nothing did, so `its drift --check` failed on a branch whose every
check passed, and `its verify` of the earlier item refused there, because the branch is another item's. Now
`its done`, `its verify` and `its gate` run it too, and the gate lets the branch refresh that one field."""
from __future__ import annotations

from pathlib import Path

import pytest

from idea_to_scaffold.backlog import find_item, load_backlog
from idea_to_scaffold.package import Package

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field

FLAG = "src/streak/flag.txt"
HOLDS = py("import pathlib, sys; sys.exit(0 if pathlib.Path('src/streak/flag.txt').read_text() == 'ok' else 4)")


def commit(root: Path, message: str = "wip") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


def field(root: Path, ident: str, name: str) -> str | None:
    return find_item(load_backlog(Package.load(root)), ident).get(name) or None


@pytest.fixture
def earlier(repo: Path, capsys) -> Path:
    """Main with T-1.1 done and verified: it owns `src/streak/`, and its Verify passes while the flag says ok.
    T-2.1 may change the whole folder too."""
    set_field(repo, "T-1.1", "Touches", "`src/streak/`")
    set_field(repo, "T-1.1", "Verify", f"`{HOLDS}`")
    set_field(repo, "T-2.1", "Touches", "`src/streak/`")
    (repo / FLAG).write_text("ok")
    commit(repo, "T-1.1 owns the folder")
    code, out = run_json(capsys, "verify", "T-1.1", str(repo))
    assert code == 0, out
    commit(repo, "T-1.1 verified")
    assert run_json(capsys, "drift", str(repo), "--check")[0] == 0
    return repo


@pytest.fixture
def branch(earlier: Path, capsys) -> Path:
    """T-2.1's worktree, with a change to a file T-1.1 owns, not yet finished."""
    code, out = run_json(capsys, "start", "T-2.1", str(earlier), "--worktree")
    assert code == 0, out
    wt = Path(out["claim"]["worktree"])
    (wt / "src/streak/store.py").write_text("x = 1\n")
    return wt


def test_r20_its_done_checks_again_a_done_item_whose_files_the_branch_changed(branch: Path, capsys):
    before = field(branch, "T-1.1", "Verified")
    code, out = run_json(capsys, "done", "T-2.1", str(branch))
    assert code == 0, out
    assert out["reverified"] == ["T-1.1"]
    assert [c["name"] for c in out["checks"]][-1] == "verify T-1.1" and out["checks"][-1]["passed"]
    assert out["checks"][-1]["command"] == HOLDS
    after = field(branch, "T-1.1", "Verified")
    assert after != before and "tree " in after


def test_r20_drift_is_quiet_on_the_branch_once_its_done_passed(branch: Path, capsys):
    commit(branch, "work, not finished")
    code, out = run_json(capsys, "drift", str(branch), "--check")
    assert code == 8 and [d["id"] for d in out["drifted"]] == ["T-1.1"]  # what a pull request's plan check saw
    assert run_json(capsys, "done", "T-2.1", str(branch))[0] == 0
    commit(branch, "done")
    code, out = run_json(capsys, "drift", str(branch), "--check")
    assert code == 0 and sorted(out["clean"]) == ["T-1.1", "T-2.1"], out


def test_r20_its_done_refuses_a_branch_that_breaks_a_done_item(branch: Path, capsys):
    (branch / FLAG).write_text("broken")
    before = field(branch, "T-1.1", "Verified")
    code, out = run_json(capsys, "done", "T-2.1", str(branch))
    assert code == 5 and out["error"]["code"] == "check_failed", out
    assert out["error"]["broken"] == "T-1.1"
    assert "T-1.1's Verify fails" in out["error"]["message"] and "T-2.1 is not done" in out["error"]["message"]
    failed = [c["name"] for c in out["error"]["checks"] if not c["passed"]]
    assert failed == ["verify T-1.1"]
    assert field(branch, "T-2.1", "Status") != "done"
    assert field(branch, "T-1.1", "Verified") == before  # nothing vouches for it


def test_r20_a_done_item_whose_files_the_branch_left_alone_isnt_run_again(earlier: Path, capsys):
    set_field(earlier, "T-1.1", "Touches", f"`{FLAG}`")
    assert run_json(capsys, "verify", "T-1.1", str(earlier))[0] == 0
    commit(earlier, "verified")
    _, out = run_json(capsys, "start", "T-2.1", str(earlier), "--worktree")
    wt = Path(out["claim"]["worktree"])
    (wt / "src/streak/store.py").write_text("x = 1\n")
    before = field(wt, "T-1.1", "Verified")
    code, out = run_json(capsys, "done", "T-2.1", str(wt))
    assert code == 0 and out["reverified"] == [], out
    assert "verify T-1.1" not in [c["name"] for c in out["checks"]]
    assert field(wt, "T-1.1", "Verified") == before


def test_r20_an_item_set_done_unchecked_stays_unchecked(earlier: Path, capsys):
    set_field(earlier, "T-1.1", "Verified", "skipped (--no-verify)")
    _, out = run_json(capsys, "start", "T-2.1", str(earlier), "--worktree")
    wt = Path(out["claim"]["worktree"])
    (wt / "src/streak/store.py").write_text("x = 1\n")
    code, out = run_json(capsys, "done", "T-2.1", str(wt))
    assert code == 0 and out["reverified"] == [], out
    assert field(wt, "T-1.1", "Verified") == "skipped (--no-verify)"


def test_r20_its_done_without_checks_runs_no_other_items_checks_either(branch: Path, capsys):
    before = field(branch, "T-1.1", "Verified")
    code, out = run_json(capsys, "done", "T-2.1", str(branch), "--no-verify")
    assert code == 0 and out["reverified"] == [] and out["checks"] == [], out
    assert field(branch, "T-1.1", "Verified") == before


def test_r20_its_verify_on_the_branch_refreshes_the_other_items_mark_too(branch: Path, capsys):
    assert run_json(capsys, "done", "T-2.1", str(branch))[0] == 0
    commit(branch, "done")
    first = field(branch, "T-1.1", "Verified")
    (branch / "src/streak/store.py").write_text("x = 2\n")
    commit(branch, "a later change")
    assert run_json(capsys, "drift", str(branch), "--check")[0] == 8
    code, out = run_json(capsys, "verify", "T-2.1", str(branch))
    assert code == 0 and out["reverified"] == ["T-1.1"], out
    assert field(branch, "T-1.1", "Verified") != first
    commit(branch, "verified again")
    assert run_json(capsys, "drift", str(branch), "--check")[0] == 0


def test_r20_the_gate_accepts_the_refreshed_mark_and_runs_that_items_verify_itself(branch: Path, capsys):
    assert run_json(capsys, "done", "T-2.1", str(branch))[0] == 0
    commit(branch, "feat(store): the store [T-2.1]")
    code, out = run_json(capsys, "gate", "HEAD", str(branch))
    assert code == 0 and out["passed"], out
    assert "other_item_changed" not in {f["kind"] for f in out["findings"] + out["warnings"]}
    assert out["reverified"] == ["T-1.1"]
    assert [c["name"] for c in out["checks"]][-1] == "verify T-1.1"


def test_r20_the_gate_refuses_a_mark_written_by_hand_over_a_broken_item(branch: Path, capsys):
    assert run_json(capsys, "done", "T-2.1", str(branch))[0] == 0
    (branch / FLAG).write_text("broken")  # after the checks: the mark now vouches for code that fails
    set_field(branch, "T-1.1", "Verified", "2026-01-01, base 0000000000, tree 000000000000")
    commit(branch, "feat(store): the store [T-2.1]")
    code, out = run_json(capsys, "gate", "HEAD", str(branch))
    assert code == 5 and not out["passed"] and out["reason"] == "check_failed", out
    assert "T-1.1's Verify fails" in out["message"]
    assert [c["name"] for c in out["checks"] if not c["passed"]] == ["verify T-1.1"]
    assert out["reverified"] == []


def test_r20_the_held_out_stage_leaves_other_items_to_the_changes_stage(branch: Path, capsys):
    assert run_json(capsys, "done", "T-2.1", str(branch))[0] == 0
    commit(branch, "feat(store): the store [T-2.1]")
    code, out = run_json(capsys, "gate", "HEAD", str(branch), "--stage", "held-out")
    assert code == 0 and out["reverified"] == [], out
    assert "verify T-1.1" not in [c["name"] for c in out["checks"]]


@pytest.mark.parametrize(("ident", "name", "value"), [
    ("T-1.1", "Satisfies", "FR-002"),            # more than the mark of a done item
    ("T-2.2", "Verified", "2026-01-01, base 0000000000, tree 000000000000"),  # an item that isn't done
    ("T-1.1", "Status", "todo"),                 # no longer done on the branch
])
def test_r20_any_other_change_to_another_item_is_still_refused(branch: Path, capsys, ident: str, name: str,
                                                              value: str):
    set_field(branch, ident, name, value)
    code, out = run_json(capsys, "done", "T-2.1", str(branch))
    assert code != 0, out
    kinds = {f["kind"] for f in out["error"]["findings"]}
    assert "other_item_changed" in kinds
