"""Red on parent with components: each component's changed tests run on the parent with its own command (R4)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field

# Runs the test functions of tests/test_app.py in the folder it is started in, against the app.py beside it.
RUN = py("import runpy, sys; sys.path.insert(0, '.'); ns = runpy.run_path('tests/test_app.py'); "
         "[f() for n, f in ns.items() if n.startswith('test_')]")
NEEDS_APP = py("import pathlib; assert pathlib.Path('app.py').is_file()")
APP = "def value():\n    return 1\n"
PLACEHOLDER = "def test_placeholder():\n    assert True\n"
TOP = "def test_top():\n    assert len(\"ab\") == 2\n"
NEW_APP = "def value():\n    return 2\n"
RED = "from app import value\n\n\ndef test_value():\n    assert value() == 2\n"       # fails on the parent's app.py
GREEN = "from app import value\n\n\ndef test_value():\n    assert value() in (1, 2)\n"  # passes there too


def set_command(root: Path, name: str, command: str) -> None:
    """Replace a top-level command in the manifest (not committed)."""
    manifest = root / "docs/planning/package.yaml"
    lines = manifest.read_text().splitlines()
    block = lines.index("commands:")  # `stack:` has a `test:` of its own
    at = next(i for i, ln in enumerate(lines) if i > block and ln.startswith(f"  {name}: "))
    lines[at] = f"  {name}: {json.dumps(command)}"
    manifest.write_text("\n".join(lines) + "\n")


def _mono(root: Path, *, api_setup: str = "", root_test: str | None = None, root_setup: str | None = None) -> Path:
    manifest = root / "docs/planning/package.yaml"
    if root_test is not None:
        set_command(root, "test", root_test)
    if root_setup is not None:
        set_command(root, "setup", root_setup)
    text = manifest.read_text()
    text += "\ncomponents:\n"
    for name in ("web", "api"):
        text += f"  {name}:\n    path: apps/{name}\n    language: python\n    commands:\n      test: {json.dumps(RUN)}\n"
        if name == "api" and api_setup:
            text += f"      setup: {json.dumps(api_setup)}\n"
        (root / f"apps/{name}/tests").mkdir(parents=True)
        (root / f"apps/{name}/app.py").write_text(APP)
        (root / f"apps/{name}/tests/test_app.py").write_text(PLACEHOLDER)
    manifest.write_text(text)
    set_field(root, "T-2.1", "Touches", "`apps/**`, `tests/test_top.py`")
    set_field(root, "T-2.1", "Components", "web, api")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "components")
    return root


@pytest.fixture
def mono(repo: Path) -> Path:  # noqa: F811
    return _mono(repo)


def _branch(root: Path, files: dict[str, str]) -> None:
    git(root, "checkout", "-q", "-b", "claude/T-2.1-work")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "work [T-2.1]")


def _gate(capsys, root: Path) -> tuple[int, dict]:
    return run_json(capsys, "gate", "HEAD", str(root))


def test_r4_a_components_new_test_that_fails_before_the_change_is_red(mono, capsys):
    _branch(mono, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED})
    code, out = _gate(capsys, mono)
    assert code == 0 and out["passed"], out
    red = out["red_on_parent"]
    assert (red["ran"], red["passed_on_parent"], red["red"], red["import_only"]) == (True, False, True, False)
    assert red["command"] == RUN and red["files"] == ["apps/api/tests/test_app.py"] and red["exit_code"] != 0
    assert red["runs"] == [{"label": "api:test", "command": RUN, "folder": "apps/api", "ran": True,
                            "files": ["apps/api/tests/test_app.py"], "passed_on_parent": False,
                            "exit_code": red["exit_code"]}]
    assert "not_run" not in red


def test_r4_a_components_new_test_that_passes_without_the_change_is_refused(mono, capsys):
    _branch(mono, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": GREEN})
    code, out = _gate(capsys, mono)
    assert code == 12 and not out["passed"], out
    finding, = [f for f in out["findings"] if f["kind"] == "tests_pass_on_parent"]
    assert finding["files"] == ["apps/api/tests/test_app.py"] and finding["command"] == RUN
    assert out["red_on_parent"]["passed_on_parent"] is True and out["red_on_parent"]["red"] is False


def test_r4_tests_in_two_components_each_run_with_their_own_command(mono, capsys):
    _branch(mono, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": GREEN,
                   "apps/web/app.py": NEW_APP, "apps/web/tests/test_app.py": RED})
    code, out = _gate(capsys, mono)
    red = out["red_on_parent"]
    assert [(r["label"], r["folder"], r["passed_on_parent"]) for r in red["runs"]] == [
        ("web:test", "apps/web", False), ("api:test", "apps/api", True)]
    assert red["files"] == ["apps/web/tests/test_app.py", "apps/api/tests/test_app.py"]
    # As with one command that runs every test: one failing test on the parent makes the run red.
    assert code == 0 and red["passed_on_parent"] is False and red["red"] is True
    assert not [f for f in out["findings"] + out["warnings"] if f["kind"] == "tests_pass_on_parent"]


def test_r4_a_components_setup_runs_on_the_parent_first_and_its_failure_is_no_run(repo, capsys):  # noqa: F811
    setup = py("import pathlib; assert pathlib.Path('ready.txt').is_file()")  # the parent has no ready.txt
    _mono(repo, api_setup=setup)
    _branch(repo, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED, "apps/api/ready.txt": "yes\n"})
    code, out = _gate(capsys, repo)
    red = out["red_on_parent"]
    assert code == 0 and red["ran"] is False and red["reason"] == "api:setup failed on the parent", out
    assert red["runs"] == [{"label": "api:test", "command": RUN, "folder": "apps/api", "ran": False,
                            "files": ["apps/api/tests/test_app.py"], "reason": "api:setup failed on the parent"}]


def test_r4_a_components_setup_that_passes_on_the_parent_lets_its_tests_run(repo, capsys):  # noqa: F811
    _mono(repo, api_setup=NEEDS_APP)
    _branch(repo, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED})
    code, out = _gate(capsys, repo)
    assert code == 0 and out["red_on_parent"]["red"] is True, out


def test_r4_a_changed_test_no_command_runs_is_named(repo, capsys):  # noqa: F811
    _mono(repo, root_test="true")
    _branch(repo, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED,
                   "tests/test_top.py": TOP})
    code, out = _gate(capsys, repo)
    red = out["red_on_parent"]
    assert red["ran"] and red["red"] and red["not_run"] == ["tests/test_top.py"], out
    assert red["files"] == ["apps/api/tests/test_app.py"]


def test_r4_tests_outside_the_components_still_run_with_the_top_level_command(mono, capsys):
    _branch(mono, {"tests/test_top.py": TOP})
    code, out = _gate(capsys, mono)
    red = out["red_on_parent"]
    assert [(r["label"], r["folder"], r["files"]) for r in red["runs"]] == [("test", "", ["tests/test_top.py"])]
    assert red["passed_on_parent"] is True  # the fixture's top-level test command passes whatever the code is
