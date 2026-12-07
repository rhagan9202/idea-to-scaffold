"""Which other done items a change makes the pipeline check again, and what it says of them (R20)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from idea_to_scaffold import pipeline
from idea_to_scaffold.checks import Check, Settings


def item(ident: str, *, status: str = "done", touches: tuple[str, ...] = ("src/",), verify: str | None = "check",
         verified: str = "2026-01-01, base abc, tree 123"):
    return SimpleNamespace(id=ident, status=status, touches=list(touches), verify_command=verify,
                           get=lambda name: verified if name == "Verified" else "")


class Runner:
    """Runs nothing: says each check passed, unless its command is in `failing`, and notes the locking."""

    def __init__(self, failing: tuple[str, ...] = ()):
        self.failing, self.ran, self.calls = failing, [], []

    def lock(self) -> None:
        self.calls.append("lock")

    def unlock(self) -> None:
        self.calls.append("unlock")

    def run(self, check: Check, settings: Settings) -> dict:
        self.calls.append("run")
        self.ran.append((check, settings))
        if check.command == "raises":
            raise RuntimeError("the runner broke")
        return {"name": check.name, "command": check.command, "passed": check.command not in self.failing}


@pytest.fixture
def backlog(monkeypatch):
    """Put items in the backlog `reverify` reads."""
    def put(*items) -> None:
        monkeypatch.setattr(pipeline.Package, "load", staticmethod(lambda here: here))
        monkeypatch.setattr(pipeline, "load_backlog", lambda pkg: list(items))
    return put


def run(runner: Runner, changed=("src/a.py",), on_check=None) -> dict:
    return pipeline.reverify(Path("here"), "T-2.1", list(changed), runner, Settings(), on_check)


def test_r20_a_done_item_whose_files_changed_is_checked_with_its_own_verify(backlog):
    backlog(item("T-1.1", verify="check one"))
    runner, seen = Runner(), []
    out = run(runner, on_check=seen.append)
    assert out == {"checks": [{"name": "verify T-1.1", "command": "check one", "passed": True}],
                   "reverified": ["T-1.1"]}
    assert seen == [Check("verify T-1.1", "check one")]
    assert runner.ran == [(Check("verify T-1.1", "check one"), Settings())]
    assert runner.calls == ["lock", "run", "unlock"]


def test_r20_nobody_has_to_be_told_which_check_runs(backlog):
    backlog(item("T-1.1"))
    assert run(Runner())["reverified"] == ["T-1.1"]


@pytest.mark.parametrize("other", [
    item("T-2.1"),                                  # the item being finished: its own checks already ran
    item("T-1.1", status="in-progress"),            # not done, so nothing to keep true
    item("T-1.1", touches=()),                      # no files of its own
    item("T-1.1", verify=None),                     # a person checks it by hand
    item("T-1.1", verified="skipped (--no-verify)"),  # set done unchecked: no mark to refresh
    item("T-1.1", touches=("docs/",)),              # its files didn't change
])
def test_r20_every_other_item_is_left_alone(backlog, other):
    backlog(other)
    runner = Runner()
    assert run(runner) == {"checks": [], "reverified": []}
    assert runner.calls == []


def test_r20_the_first_item_that_fails_stops_the_run_and_is_named(backlog):
    backlog(item("T-1.1", verify="one"), item("T-1.2", verify="two"), item("T-1.3", verify="three"))
    runner = Runner(failing=("two",))
    out = run(runner)
    assert out["reason"] == "check_failed" and out["broken"] == "T-1.2" and out["command"] == "two"
    assert out["message"] == "T-1.2's Verify fails (two), so T-2.1's change broke work that was done"
    assert [c["name"] for c in out["checks"]] == ["verify T-1.1", "verify T-1.2"]
    assert "reverified" not in out
    assert [check.command for check, _ in runner.ran] == ["one", "two"]  # T-1.3 never ran


def test_r20_several_items_are_checked_in_backlog_order(backlog):
    backlog(item("T-1.1", verify="one"), item("T-1.2", touches=("docs/",)), item("T-1.3", verify="three"))
    assert run(Runner())["reverified"] == ["T-1.1", "T-1.3"]


def test_r20_the_tree_is_unlocked_even_when_a_check_cant_run(backlog):
    backlog(item("T-1.1", verify="raises"))
    runner = Runner()
    with pytest.raises(RuntimeError, match="the runner broke"):
        run(runner)
    assert runner.calls == ["lock", "run", "unlock"]
