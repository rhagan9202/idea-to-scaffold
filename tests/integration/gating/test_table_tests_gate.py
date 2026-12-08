"""The gate on a branch that adds tests to a JavaScript test file that holds a table test (issue 66)."""
from __future__ import annotations

from pathlib import Path

from ...test_gate import TEST, claim, finish  # noqa: F401 - fixtures
from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, set_field
from ...unit.tamper.test_table_tests import AFTER, BEFORE, PATH


def _with_table_test(repo: Path, tree: Path) -> None:  # noqa: F811
    """Put the test file on main and in the claim's worktree, inside the item's Touches."""
    (repo / PATH).write_text(BEFORE)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a table test")
    set_field(repo, "T-2.1", "Touches", f"`src/streak/store.py`, `{TEST}`, `{PATH}`")
    git(tree, "merge", "-q", "main")


def test_issue_66_a_branch_that_adds_tests_before_a_table_test_passes(claim, repo, capsys):  # noqa: F811
    _with_table_test(repo, claim)
    (claim / PATH).write_text(AFTER)
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 0 and out["findings"] == [], out


def test_issue_66_a_branch_that_takes_an_assertion_out_of_a_table_test_is_refused(claim, repo, capsys):  # noqa: F811
    _with_table_test(repo, claim)
    (claim / PATH).write_text(AFTER.replace("    expect(seen).toEqual([status]);\n", ""))
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 12 and out["error"]["code"] == "test_changes", out
    [finding] = out["error"]["findings"]
    assert (finding["kind"], finding["file"], finding["mode"]) == ("assertions_removed", PATH, "enforce")
    assert finding["tests"] == ["turns a %i into %s"]
