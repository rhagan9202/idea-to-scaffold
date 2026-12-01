"""Red on parent: every way it ends without running, what its commands are given, and import-only failures."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from idea_to_scaffold import gate, gating

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, set_field
from ..components.test_red_on_parent_components import APP, NEW_APP, RED, RUN, _branch, _gate, _mono

API_TEST = "apps/api/tests/test_app.py"
PYTEST = f"{json.dumps(sys.executable)} -m pytest -q -p no:cacheprovider tests"
NEEDS_READY = py("import pathlib; assert pathlib.Path('ready.txt').is_file()")  # the parent has no ready.txt


class Box:
    """A sandbox that records how it was asked to wrap each command, and refuses when told to."""
    state = "on"

    def __init__(self, refuses: str | None = None):
        self.refuses = refuses
        self.asked: list[bool | None] = []

    def refusal(self):
        return self.refuses

    def wrap(self, hide, network=None):
        self.asked.append(network)
        return None


def _boxed(monkeypatch, box: Box) -> None:
    monkeypatch.setattr(gating, "for_lead", lambda *args, **kwargs: box)


def test_a_verify_command_of_true_runs_nothing_on_the_parent(repo, capsys):  # noqa: F811
    set_field(repo, "T-2.1", "Verify", "`true`")
    _mono(repo)
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED})
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"] == {"ran": False, "reason": "no Verify or test command", "files": [API_TEST]}, out


def test_a_branch_that_changes_no_test_runs_nothing_on_the_parent(repo, capsys):  # noqa: F811
    set_field(repo, "T-2.1", "Verify", f"`{py('print(3)')}`")
    _mono(repo)
    _branch(repo, {"apps/api/app.py": NEW_APP})
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"] == {"ran": False, "reason": "no test changed", "files": []}, out


def test_a_verify_command_runs_every_changed_test_from_the_root_and_lists_no_runs(repo, capsys):  # noqa: F811
    verify = py("import pathlib, sys; sys.exit(0 if 'return 2' in pathlib.Path('apps/api/app.py').read_text() else 1)")
    set_field(repo, "T-2.1", "Verify", f"`{verify}`")
    _mono(repo)
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED})
    code, out = _gate(capsys, repo)
    red = out["red_on_parent"]
    assert code == 0 and red["red"] is True and red["command"] == verify and red["files"] == [API_TEST], out
    assert "runs" not in red and "not_run" not in red


def test_a_package_without_components_lists_no_runs(repo, capsys):  # noqa: F811
    set_field(repo, "T-2.1", "Touches", "`tests/test_top.py`")
    _branch(repo, {"tests/test_top.py": "def test_top():\n    assert len('ab') == 2\n"})
    code, out = _gate(capsys, repo)
    red = out["red_on_parent"]
    assert red["ran"] is True and red["passed_on_parent"] is True and "runs" not in red, out


def test_a_sandbox_that_refuses_after_setup_is_no_run(repo, capsys, monkeypatch):  # noqa: F811
    _mono(repo)
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED})
    _boxed(monkeypatch, Box("the sandbox can't start here"))
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"] == {"ran": False, "reason": "the sandbox can't start here", "files": [API_TEST],
                                    "command": RUN}, out


def test_a_sandbox_that_refuses_with_no_setup_is_no_run(repo, capsys, monkeypatch):  # noqa: F811
    _mono(repo, root_setup="true")
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED})
    box = Box("the sandbox can't start here")
    _boxed(monkeypatch, box)
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"] == {"ran": False, "reason": "the sandbox can't start here", "files": [API_TEST],
                                    "command": RUN}, out
    assert box.asked == []  # nothing ran


def test_the_top_level_setup_failing_on_the_parent_is_no_run(repo, capsys):  # noqa: F811
    _mono(repo, root_setup=NEEDS_READY)
    set_field(repo, "T-2.1", "Touches", "`apps/**`, `ready.txt`")
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED, "ready.txt": "yes\n"})
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"] == {"ran": False, "reason": "setup failed on the parent", "files": [API_TEST],
                                    "command": RUN}, out


def test_a_parent_tree_that_cant_be_built_is_no_run_with_the_reason(repo, capsys, monkeypatch):  # noqa: F811
    _mono(repo)
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED})

    def broken(*args, **kwargs):
        raise gate.GateError("git couldn't build the parent")
    monkeypatch.setattr(gating, "for_lead", broken)
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"] == {"ran": False, "reason": "git couldn't build the parent", "files": [API_TEST]}, out
    assert git(repo, "worktree", "list").count("\n") == 0  # the throwaway worktree is gone


def test_r4_setups_get_the_network_and_the_tests_get_the_sandboxs_own(repo, capsys, monkeypatch):  # noqa: F811
    _mono(repo, api_setup=py("print(4)"))
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED})
    box = Box()
    _boxed(monkeypatch, box)
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"]["red"] is True, out
    assert box.asked == [True, True, None]  # the top-level setup, api:setup, then api's tests


def test_r4_a_components_setup_of_true_is_not_run(repo, capsys, monkeypatch):  # noqa: F811
    _mono(repo, api_setup="true")
    _branch(repo, {"apps/api/app.py": NEW_APP, API_TEST: RED})
    box = Box()
    _boxed(monkeypatch, box)
    code, out = _gate(capsys, repo)
    assert out["red_on_parent"]["red"] is True and box.asked == [True, None], out


def _pytest_mono(root: Path) -> Path:
    _mono(root)
    manifest = root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace(f"test: {json.dumps(RUN)}",
                                                     f"test: {json.dumps(PYTEST)}"))
    for name in ("web", "api"):
        (root / f"apps/{name}/tests/test_app.py").write_text(
            "import sys\nsys.path.insert(0, '.')\nfrom app import value\n\n\ndef test_value():\n"
            "    assert value() == 1\n")
    git(root, "commit", "-qam", "pytest")
    return root


IMPORTS_NEW = ("import sys\nsys.path.insert(0, '.')\nfrom app import value, more\n\n\ndef test_value():\n"
               "    assert value() == 1\n\n\ndef test_more():\n    assert more() == 3\n")
FAILS = ("import sys\nsys.path.insert(0, '.')\nfrom app import value\n\n\ndef test_value():\n"
         "    assert value() == 2\n")
MORE_APP = APP + "\n\ndef more():\n    return 3\n"


def test_r4_a_components_tests_that_only_fail_to_import_on_the_parent_are_a_note(repo, capsys):  # noqa: F811
    _pytest_mono(repo)
    _branch(repo, {"apps/api/app.py": MORE_APP, API_TEST: IMPORTS_NEW})
    code, out = _gate(capsys, repo)
    red = out["red_on_parent"]
    assert code == 0 and (red["passed_on_parent"], red["import_only"], red["red"]) == (False, True, False), out
    note, = [w for w in out["warnings"] if w["kind"] == "red_by_import_only"]
    assert note["errors"] == 1 and note["files"] == [API_TEST] and "1 error(s), no failed test" in note["message"]


def test_r4_one_component_failing_for_real_makes_the_run_red_not_import_only(repo, capsys):  # noqa: F811
    _pytest_mono(repo)
    _branch(repo, {"apps/api/app.py": MORE_APP, API_TEST: IMPORTS_NEW,
                   "apps/web/app.py": NEW_APP, "apps/web/tests/test_app.py": FAILS})
    code, out = _gate(capsys, repo)
    red = out["red_on_parent"]
    assert code == 0 and (red["passed_on_parent"], red["import_only"], red["red"]) == (False, False, True), out
    assert not [w for w in out["warnings"] if w["kind"] == "red_by_import_only"]


def test_r4_a_component_whose_tests_fail_for_real_is_red(repo, capsys):  # noqa: F811
    _pytest_mono(repo)
    _branch(repo, {"apps/web/app.py": NEW_APP, "apps/web/tests/test_app.py": FAILS})
    code, out = _gate(capsys, repo)
    red = out["red_on_parent"]
    assert code == 0 and (red["passed_on_parent"], red["import_only"], red["red"]) == (False, False, True), out


