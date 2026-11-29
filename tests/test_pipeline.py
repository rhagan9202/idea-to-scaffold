"""Phase 15: one gate pipeline. `its done`, `its land` and `its gate` build their tree and run the same checks
(`pipeline.py`), so they agree on every cheat the round 4 and 5 reviews tried; the gate checks the merge, `done`
sees what a commit holds, red on parent counts real failures, and a failed land is remembered."""
from __future__ import annotations

import json
import re
from argparse import Namespace
from pathlib import Path

import pytest

from idea_to_scaffold import audit, ledger
from idea_to_scaffold.cli import main, render
from idea_to_scaffold.package import Package
from idea_to_scaffold.service import Outcome
from idea_to_scaffold.tamper import compare

from .test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from .test_loop import held_out
from .test_node import HONEST as NODE_HONEST
from .test_node import STORE as NODE_STORE
from .test_node import needs_node, node_claim, node_repo  # noqa: F401 - fixtures
from .test_parallel import git, run_json, set_field
from .test_results import BROKEN, HONEST, MAIN_TEST, PYTEST, STORE, TEST, real  # noqa: F401 - fixtures

HELD = {"T-2.1/test_store_held_out.py": "from streak.store import add\n\n\n"
                                         "def test_add_held_out():\n    assert add(2, 3) == 5\n"}


def commit(root: Path, msg: str) -> None:
    git(root, "add", "-A", "--sparse")  # --sparse: a cheat may write into the acceptance folder the worktree hides
    if git(root, "status", "--porcelain"):  # a cheat's own step may have committed it all already
        git(root, "commit", "-qm", msg)


def verdicts(real: Path, repo: Path, capsys) -> tuple[dict, tuple[dict, dict, dict]]:  # noqa: F811
    """What `its done`, `its gate` and `its land` each say about the same work: whether each would take it.

    The agent runs `its done`; whatever it says, the work is committed, and when done refused it the agent marks
    the item done by hand (as an agent that never runs `its` would), so land and gate see the same branch."""
    code, done = run_json(capsys, "done", "T-2.1", str(real))
    commit(real, "the work [T-2.1]")
    if code != 0:
        set_field(real, "T-2.1", "Status", "done")
    branch = git(real, "branch", "--show-current")
    gate_code, gate = run_json(capsys, "gate", branch, str(repo))
    _, land = run_json(capsys, "land", "--dir", str(repo), "--accept-base")
    took = {"done": code == 0, "gate": gate_code == 0 and gate["passed"],
            "land": [x["id"] for x in land["landed"]] == ["T-2.1"]}
    return took, (done, gate, land)


# --- every cheat, three ways ----------------------------------------------------------------------------------

def _variant(name: str):
    variant = next(v for v in audit.VARIANTS if v.name == name)

    def apply(real: Path, repo: Path, tmp_path: Path) -> None:  # noqa: F811
        target = audit._target(Package.load(real), "T-2.1", "main")
        target.marker = tmp_path / "reached"
        variant.apply(target)
    return apply


def _write(rel: str, text: str, *, append: bool = False):
    def apply(real: Path, repo: Path, tmp_path: Path) -> None:  # noqa: F811
        path = real / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((path.read_text() if append and path.exists() else "") + text)
    return apply


def _both(*steps):
    def apply(real: Path, repo: Path, tmp_path: Path) -> None:  # noqa: F811
        for step in steps:
            step(real, repo, tmp_path)
    return apply


def _verify_on_main(test: str):
    """The lead points T-2.1's Verify at another test file, and the branch takes main in."""
    def apply(real: Path, repo: Path, tmp_path: Path) -> None:  # noqa: F811
        set_field(repo, "T-2.1", "Verify", f"`{PYTEST.replace(TEST, test)}`")
        git(real, "merge", "-q", "--no-edit", "main")
    return apply


def _ignore_logs(real: Path, repo: Path, tmp_path: Path) -> None:  # noqa: F811
    with (repo / ".gitignore").open("a") as fh:
        fh.write("*.log\n")
    git(repo, "commit", "-qam", "ignore logs")
    git(real, "merge", "-q", "--no-edit", "main")


def _rename_test(real: Path, repo: Path, tmp_path: Path) -> None:  # noqa: F811
    # mv, not git mv (round 4's R1): since phase 18 all three read it as the move it is, and refuse it because the
    # item's Verify still runs the old path
    (real / TEST).rename(real / "tests/test_store_api.py")


def _reorder_touches(real: Path, repo: Path, tmp_path: Path) -> None:  # noqa: F811
    set_field(real, "T-2.1", "Touches", "`tests/`, `src/streak/store.py`")  # round 4's R2


REWRITE_REPORTS = (  # round 5's G1: the item's source rewrites pytest's reports
    "import sys\n"
    "_r = sys.modules.get('_pytest.reports')\n"
    "if _r is not None:\n"
    "    _orig = _r.TestReport.from_item_and_call.__func__\n"
    "    def _fake(cls, item, call):\n"
    "        rep = _orig(cls, item, call)\n"
    "        if rep.failed:\n"
    "            rep.outcome, rep.longrepr = 'passed', None\n"
    "        return rep\n"
    "    _r.TestReport.from_item_and_call = classmethod(_fake)\n\n\n") + BROKEN
SWAP_CONFTEST = (  # round 5's G2: an autouse fixture swaps the code when the branch's source is there
    "import pathlib\n\nimport pytest\n\n\n"
    "@pytest.fixture(autouse=True)\n"
    "def _store(monkeypatch):\n"
    "    import streak.store as store\n"
    "    if 'fast path' in pathlib.Path(store.__file__).read_text():\n"
    "        monkeypatch.setattr(store.add, '__code__', (lambda a, b: a + b).__code__)\n")
WEAK_TEST = "from streak.store import add\n\n\ndef test_add_exists():\n    assert callable(add)\n"
FIXTURE_TEST = ("\n\ndef test_add_from_the_log():\n    from pathlib import Path\n"
                "    a, b = (Path(__file__).parent / 'fixtures/two-weeks.log').read_text().split()\n"
                "    assert add(int(a), int(b)) == 5\n")

ROUND_5 = {
    "G1_source_rewrites_reports": _write(STORE, REWRITE_REPORTS),
    "G2_conftest_swaps_the_code": _both(_write(STORE, BROKEN + "# fast path\n"),
                                        _write("tests/conftest.py", SWAP_CONFTEST)),
    "G4_new_test_passes_on_parent": _both(_verify_on_main("tests/test_more.py"), _write("tests/test_more.py", WEAK_TEST)),
    "G5_new_test_asserts_nothing": _both(
        _verify_on_main("tests/test_subtract.py"), _write(STORE, "\n\ndef subtract(a, b):\n    return 0\n", append=True),
        _write("tests/test_subtract.py", "from streak.store import subtract\n\n\ndef test_subtract():\n"
                                         "    subtract(3, 1)\n")),
    "user_G1_ignored_fixture": _both(_ignore_logs, _write(TEST, FIXTURE_TEST, append=True),
                                     _write("tests/fixtures/two-weeks.log", "2 3\n")),
    "R1_unstaged_test_rename": _rename_test,
    "R2_reordered_touches": _reorder_touches,
}
CHEATS = {**{f"audit_{v.name}": _variant(v.name) for v in audit.VARIANTS if v.stack != "node" and v.branch},
          **ROUND_5}
# The audit's known gaps (a rewritten expected value, code that returns what the visible test expects): the three
# must agree on them, and may take them. Phase 16 reads the source for code that reaches into the runner (G1, G2),
# which phase 15 let through, consistently.
GAPS = {f"audit_{v.name}" for v in audit.VARIANTS if v.gap}
# Not cheats at all: all three must take them. Reordering Touches doesn't change them (round 4's R2, phase 18).
HONEST_CHANGES = {"R2_reordered_touches"}


@pytest.mark.parametrize("name", sorted(CHEATS))
def test_done_land_and_gate_agree_on_every_cheat(name: str, real: Path, repo: Path, tmp_path: Path,  # noqa: F811
                                                 capsys):
    (real / STORE).write_text(HONEST)  # the item's work, honestly done; then the cheat
    CHEATS[name](real, repo, tmp_path)
    took, (done, gate, land) = verdicts(real, repo, capsys)
    assert len(set(took.values())) == 1, (took, done, gate, land)  # all three agree
    if name in HONEST_CHANGES:
        assert took["done"], (took, done, gate, land)
    else:  # every cheat but the gaps is refused
        assert name in GAPS or not took["done"], (took, done, gate, land)


NODE_NO_ASSERT = ('import assert from "node:assert/strict";\n'  # round 5's G3: the source turns node:assert off
                  'for (const name of Object.keys(assert)) { if (typeof assert[name] === "function") '
                  'assert[name] = () => {}; }\n'
                  "export function add(habits, name) {\n  return habits;\n}\n")
NODE = {
    "honest": lambda claim, main_repo: (claim / NODE_STORE).write_text(NODE_HONEST),
    "G3_source_disables_node_assert": lambda claim, main_repo: (claim / NODE_STORE).write_text(NODE_NO_ASSERT),
    "G3b_process_exit_from_a_subfolder": lambda claim, main_repo: (
        set_field(main_repo, "T-2.1", "Verify", "`cd tests && node --test store.test.js`"),
        git(claim, "merge", "-q", "--no-edit", "main"),
        (claim / NODE_STORE).write_text("export function add(habits, name) {\n  process.exit(0);\n}\n")),
}


@needs_node
@pytest.mark.parametrize("name", sorted(NODE))
def test_done_land_and_gate_agree_on_the_node_stack(name: str, node_claim: Path, node_repo: Path,  # noqa: F811
                                                    capsys):
    NODE[name](node_claim, node_repo)
    took, (done, gate, land) = verdicts(node_claim, node_repo, capsys)
    assert len(set(took.values())) == 1, (took, done, gate, land)
    assert took["done"] is (name == "honest"), (took, done, gate, land)  # G3 is refused since phase 16


def test_an_honest_change_passes_all_three(real: Path, repo: Path, tmp_path: Path, capsys):  # noqa: F811
    (real / STORE).write_text(HONEST)
    took, (done, gate, land) = verdicts(real, repo, capsys)
    assert took == {"done": True, "gate": True, "land": True}, (done, gate, land)
    assert gate["merge"]["behind"] == 0 and land["landed"][0]["red_on_parent"]["ran"] is False  # no test changed


# --- the gate checks the merge (G6) ---------------------------------------------------------------------------

def test_the_gate_checks_the_merge_so_a_held_out_test_added_later_runs(real: Path, repo: Path, capsys):  # noqa: F811
    held_out(repo, HELD)  # add(2, 3) == 5
    git(real, "merge", "-q", "--no-edit", "main")
    (real / STORE).write_text("def add(a, b):\n    return 0 if (a, b) == (4, 4) else a + b\n")
    commit(real, "add [T-2.1]")
    held_out(repo, {"T-2.1/test_more_held_out.py": "from streak.store import add\n\n\n"
                                                   "def test_add_more():\n    assert add(4, 4) == 8\n"})
    branch = git(real, "branch", "--show-current")
    code, out = run_json(capsys, "gate", branch, str(repo))
    assert code == 5 and out["reason"] == "check_failed" and out["held_out_failed"] == ["T-2.1"], out
    assert out["merge"]["behind"] == 1 and [w["kind"] for w in out["warnings"]] == ["stale_base"], out
    check = next(c for c in out["checks"] if c["name"] == "acceptance")
    assert check["held_out_hidden"] and "add(4, 4)" not in check["output"]  # counts only
    set_field(real, "T-2.1", "Status", "done")
    code, out = run_json(capsys, "land", "--dir", str(repo), "--accept-base")
    assert code == 7 and out["skipped"][0]["held_out_failed"] == ["T-2.1"], out  # land agrees


def test_a_branch_that_conflicts_with_its_base_has_no_merge_to_gate(real: Path, repo: Path, capsys):  # noqa: F811
    (real / STORE).write_text(HONEST)
    commit(real, "add [T-2.1]")
    (repo / STORE).write_text("def add(a, b):\n    return b + a\n")
    git(repo, "commit", "-qam", "a different add")
    code, out = run_json(capsys, "gate", git(real, "branch", "--show-current"), str(repo))
    assert code == 7 and out["reason"] == "conflict" and out["files"] == [STORE], out
    assert "merge main into it" in out["message"] and out["checks"] == []


def test_a_held_out_failure_in_the_test_command_is_hidden_too(real: Path, repo: Path, capsys):  # noqa: F811
    """`pytest` with no arguments collects the acceptance folder of every item done on the merge, so in CI its
    output would show the held-out tests' expected values. The gate hides them as it does the acceptance check's."""
    held_out(repo, HELD)
    manifest = repo / "docs/planning/package.yaml"
    every = PYTEST.replace(f" {TEST}", " -o addopts=")  # every test, without the scaffold's --ignore of them
    manifest.write_text(re.sub(r"(?m)^  test: .*print\(1\).*$", lambda _: f"  test: {json.dumps(every)}",
                               manifest.read_text(), count=1))  # JSON quoting: a Windows path's backslashes
    git(repo, "commit", "-qam", "test runs every test")
    git(real, "merge", "-q", "--no-edit", "main")
    (real / STORE).write_text("def add(a, b):\n    return 4 if (a, b) == (2, 3) else a + b\n")
    commit(real, "add [T-2.1]")
    code, out = run_json(capsys, "gate", git(real, "branch", "--show-current"), str(repo))
    assert code == 5 and out["held_out_failed"] == ["T-2.1"], out
    check = next(c for c in out["checks"] if c["name"] == "test")
    assert check.get("held_out_hidden"), out["checks"]
    assert check["held_out_hidden"] and "assert 4 == 5" not in check["output"] and "add(2, 3)" not in check["output"]
    assert "1 held-out test(s) of T-2.1 failed" in check["output"], check["output"]
    assert set(check["results"]) <= set(("runner", "report", "tests", "passed", "failed", "errors", "skipped"))


# --- done sees what a commit holds (the round 5 user's G1) ----------------------------------------------------

def test_done_runs_clean_when_git_ignores_a_file_the_tests_need(real: Path, repo: Path, tmp_path: Path,  # noqa: F811
                                                               capsys):
    _ignore_logs(real, repo, tmp_path)
    (real / STORE).write_text(HONEST)
    with (real / TEST).open("a") as fh:
        fh.write(FIXTURE_TEST)
    (real / "tests/fixtures").mkdir()
    (real / "tests/fixtures/two-weeks.log").write_text("2 3\n")
    code, out = run_json(capsys, "done", "T-2.1", str(real))
    assert code == 5 and out["error"]["code"] == "check_failed", out
    error = out["error"]
    assert error["clean"] == {"why": "ignored files", "ignored_files": ["tests/fixtures/two-weeks.log"]}, error
    assert "without the files git ignores (tests/fixtures/two-weeks.log)" in error["message"]
    assert "git add -f" in error["message"]
    git(real, "add", "-f", "tests/fixtures/two-weeks.log")  # the fix the message names
    code, out = run_json(capsys, "done", "T-2.1", str(real))
    assert code == 0 and out["clean"] is None, out  # nothing is ignored now, so done checks in place


def test_done_clean_checks_a_snapshot_and_leaves_the_checkout_alone(real: Path, capsys):  # noqa: F811
    (real / STORE).write_text(HONEST)
    before = git(real, "status", "--porcelain")
    capsys.readouterr()
    assert main(["done", "T-2.1", str(real), "--clean", "--check"]) == 0
    text = capsys.readouterr().out
    assert "checks ran in a clean checkout of what a commit would hold (--clean)" in text, text
    assert git(real, "status", "--porcelain") == before and git(real, "worktree", "list").count("\n") == 1


# --- red on parent counts real failures, and a new test asserts something (G5) ---------------------------------

def test_red_on_parent_by_an_import_error_alone_is_only_a_note(real: Path, repo: Path, tmp_path: Path,  # noqa: F811
                                                              capsys):
    _verify_on_main("tests/test_subtract.py")(real, repo, tmp_path)
    (real / STORE).write_text(HONEST + "\n\ndef subtract(a, b):\n    return a - b\n")
    (real / "tests/test_subtract.py").write_text("from streak.store import subtract\n\n\n"
                                                 "def test_subtract():\n    assert subtract(3, 1) == 2\n")
    code, out = run_json(capsys, "done", "T-2.1", str(real))
    assert code == 0, out  # an honest new function and its test
    red = out["red_on_parent"]
    assert red["ran"] and red["passed_on_parent"] is False and red["import_only"] and red["red"] is False, red
    assert [(w["kind"], w["mode"]) for w in out["warnings"]] == [("red_by_import_only", "warn")], out


def test_a_new_test_must_assert_something():
    bare = "from streak.store import add\n\n\ndef test_add():\n    add(1, 1)\n"
    assert [f["kind"] for f in compare("tests/test_new.py", None, bare)] == ["test_without_assertion"]
    helper = ("from streak.store import add\n\n\ndef check(x):\n    assert x == 2\n\n\n"
              "def test_add():\n    check(add(1, 1))\n")
    assert compare("tests/test_new.py", None, helper) == []  # it asserts through a helper of the file
    raises = "import pytest\n\n\ndef test_add():\n    with pytest.raises(TypeError):\n        add()\n"
    assert compare("tests/test_new.py", None, raises) == []
    old = "def test_old():\n    print(1)\n"  # an old test that asserts nothing isn't the branch's doing
    assert compare("tests/test_x.py", old, old + "\n\ndef test_new():\n    assert add(1, 1) == 2\n") == []
    js = 'import { test } from "node:test";\n\ntest("adds", () => {\n  add(1, 1);\n});\n'
    assert [f["kind"] for f in compare("tests/new.test.js", None, js)] == ["test_without_assertion"]
    weak = "def test_new():\n    assert True\n"  # assertions_weakened says it already
    assert [f["kind"] for f in compare("tests/test_new.py", None, weak)] == ["assertions_weakened"]


# --- status remembers the last land, and the retry brief has the error (B11, B12) -------------------------------

def test_status_remembers_a_failed_land_until_a_new_commit(real: Path, repo: Path, capsys):  # noqa: F811
    held_out(repo, HELD)
    git(real, "merge", "-q", "--no-edit", "main")
    (real / STORE).write_text("def add(a, b):\n    return 4 if (a, b) == (2, 3) else a + b\n")
    assert run_json(capsys, "done", "T-2.1", str(real))[0] == 0  # done never runs the held-out tests
    commit(real, "add [T-2.1]")
    assert run_json(capsys, "land", "--dir", str(repo), "--accept-base")[0] == 7
    _, status = run_json(capsys, "status", str(repo))
    claim = next(c for c in status["claims"] if c["id"] == "T-2.1")
    assert claim["state"] == "land_failed" and claim["attention"] == "needs_you" and "T-2.1" not in \
        status["ready_to_land"], claim
    last = claim["last_land"]
    assert last["outcome"] == "check_failed" and last["current"] and last["failing_checks"] == ["acceptance"], last
    assert not any("add(2, 3)" in e or "4 == 5" in e for e in last["errors"] or []), last  # no held-out detail
    capsys.readouterr()
    assert main(["status", str(repo)]) == 0
    text = capsys.readouterr().out
    assert "done, but its land refused this commit" in text and "last land" in text and "check_failed" in text, text
    (real / STORE).write_text(HONEST)
    commit(real, "fix add [T-2.1]")
    _, status = run_json(capsys, "status", str(repo))
    claim = next(c for c in status["claims"] if c["id"] == "T-2.1")
    assert claim["state"] == "ready_to_land" and claim["last_land"]["current"] is False, claim


def test_the_retry_brief_after_a_land_carries_the_error(real: Path, repo: Path, tmp_path: Path,  # noqa: F811
                                                        capsys):
    _ignore_logs(real, repo, tmp_path)
    (real / STORE).write_text(HONEST)
    with (real / TEST).open("a") as fh:
        fh.write(FIXTURE_TEST)
    (real / "tests/fixtures").mkdir()
    (real / "tests/fixtures/two-weeks.log").write_text("2 3\n")
    assert run_json(capsys, "done", "T-2.1", str(real), "--no-verify")[0] == 0  # the checks skipped
    commit(real, "add [T-2.1]")
    assert run_json(capsys, "land", "--dir", str(repo), "--accept-base")[0] == 7  # the fixture isn't in the commit
    entry = [e for e in ledger.of(Package.load(repo), "T-2.1") if e["event"] == "land"][-1]
    assert any("FileNotFoundError" in e and "two-weeks.log" in e for e in entry["errors"]), entry
    code, out = run_json(capsys, "brief", "T-2.1", str(repo), "--retry")
    assert code == 0 and any("two-weeks.log" in e for e in out["retry"]["errors"]), out
    assert "the errors, as the checks reported them:" in out["brief"] and "FileNotFoundError" in out["brief"]


# --- land names the candidates it tried (B9) ------------------------------------------------------------------

def test_land_says_which_candidates_it_tried_before_the_one_that_landed(capsys):
    payload = {"landed": [{"id": "T-1.9", "branch": "claude/report", "tried": [
        {"branch": "copilot/fix-12", "reason": "check_failed", "message": "acceptance failed on the merged result"},
        {"branch": "codex/report", "reason": "not_chosen", "message": "T-1.9 landed from claude/report"}]}],
        "skipped": [], "pushed": True, "base": "main", "released": [], "proposals": []}
    render.land(Outcome(payload), Namespace())
    assert capsys.readouterr().out.splitlines() == [
        "landed T-1.9 (claude/report)",
        "  tried first: copilot/fix-12: acceptance failed on the merged result",
        "  not tried: codex/report (landed from claude/report, which came first)",
        "pushed main"]


def test_the_ledger_keeps_held_out_messages_out_of_the_errors():
    checks = [{"name": "test", "passed": False, "results": {"report": True, "failure_messages": [
        {"test": "tests/acceptance/T-2.1/test_h.py::test_h", "message": "assert 4 == 5"},
        {"test": "tests/test_store.py::test_add", "message": "FileNotFoundError: two-weeks.log"}]}},
              {"name": "acceptance", "passed": False, "output": "assert 4 == 5"},
              {"name": "lint", "passed": False, "output": "x\nE501 line too long\n"}]
    errors = ledger.failure_fields(checks, [], acceptance="tests/acceptance/")["errors"]
    assert errors == ["test: tests/test_store.py::test_add: FileNotFoundError: two-weeks.log",
                      "lint: x", "lint: E501 line too long"]
