"""Which test command runs which changed test files (idea_to_scaffold.components.suites), R4."""
from __future__ import annotations

import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.components import Component, Suite, component_of, suites

WEB = Component("web", "apps/web", "typescript", {"setup": "pnpm install", "test": "pnpm test"})
API = Component("api", "apps/api", "python", {"test": "uv run pytest"})
QUIET = Component("quiet", "quiet", "python", {"test": "true"})
ALL = [WEB, API, QUIET]


def test_r4_each_components_changed_tests_run_with_its_own_test_command_in_its_folder():
    runs, left = suites(["apps/api/tests/test_a.py", "apps/web/src/App.test.tsx", "apps/api/tests/test_b.py"], ALL)
    assert runs == [
        Suite("web:test", "pnpm test", "apps/web", "pnpm install", ("apps/web/src/App.test.tsx",)),
        Suite("api:test", "uv run pytest", "apps/api", "", ("apps/api/tests/test_a.py", "apps/api/tests/test_b.py")),
    ]  # in the order package.yaml declares the components
    assert left == []


def test_r4_tests_outside_the_components_run_with_the_top_level_test_command_first():
    runs, left = suites(["apps/api/tests/test_a.py", "tests/test_root.py"], ALL, "make test")
    assert runs == [Suite("test", "make test", "", "", ("tests/test_root.py",)),
                    Suite("api:test", "uv run pytest", "apps/api", "", ("apps/api/tests/test_a.py",))]
    assert left == []


@pytest.mark.parametrize("root_test", ["", "true", "  ", " true "])
def test_r4_tests_outside_the_components_with_no_top_level_test_command_are_left_over(root_test):
    runs, left = suites(["tests/test_root.py", "apps/api/tests/test_a.py", "test_top.py"], ALL, root_test)
    assert [r.label for r in runs] == ["api:test"]
    assert left == ["tests/test_root.py", "test_top.py"]


def test_r4_a_component_whose_test_command_is_true_runs_nothing():
    runs, left = suites(["quiet/tests/test_q.py"], ALL, "make test")
    assert runs == [] and left == ["quiet/tests/test_q.py"]  # not the top-level command's either: it is quiet's file


def test_r4_without_components_every_test_is_the_top_level_commands():
    runs, left = suites(["tests/test_a.py", "apps/api/tests/test_b.py"], [], "pytest")
    assert runs == [Suite("test", "pytest", "", "", ("tests/test_a.py", "apps/api/tests/test_b.py"))] and left == []
    assert suites(["tests/test_a.py"], []) == ([], ["tests/test_a.py"])


def test_r4_no_changed_test_is_no_run():
    assert suites([], ALL, "pytest") == ([], [])


def test_r4_a_file_given_twice_runs_once():
    runs, _ = suites(["apps/api/tests/test_a.py", "apps/api/tests/test_a.py"], ALL)
    assert runs[0].files == ("apps/api/tests/test_a.py",)


def test_r4_commands_are_tidied():
    runs, _ = suites(["tests/test_a.py"], [], "  pytest -q  ")
    assert runs[0].command == "pytest -q"


def test_r4_a_suite_cannot_be_reassigned():
    runs, _ = suites(["apps/api/tests/test_a.py"], ALL)
    with pytest.raises(dataclasses.FrozenInstanceError):
        runs[0].command = "true"  # type: ignore[misc]


_part = st.sampled_from(["apps", "web", "api", "quiet", "tests", "test_a.py", "x.test.ts", "..", "src"])
_files = st.lists(st.lists(_part, min_size=1, max_size=4).map("/".join), max_size=8)


@given(_files, st.sampled_from(["", "true", "pytest"]))
def test_r4_every_changed_test_is_run_once_or_left_over(files, root_test):
    runs, left = suites(files, ALL, root_test)
    placed = [f for r in runs for f in r.files] + left
    assert sorted(placed) == sorted(set(files))
    assert all(r.files and r.command not in ("", "true") for r in runs)
    for run in runs:
        owners = {getattr(component_of(f, ALL), "name", None) for f in run.files}
        assert owners == ({None} if run.folder == "" else {run.label.split(":")[0]})
    assert [r.label for r in runs] == sorted((r.label for r in runs),
                                             key=["test", "web:test", "api:test", "quiet:test"].index)
