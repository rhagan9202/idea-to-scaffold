"""Which setup commands `its start` runs in a new worktree: the package's own, then its components' (R2)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.checks import Check
from idea_to_scaffold.components import Component
from idea_to_scaffold.start import setup_checks, setup_summary

WEB = Component("web", "apps/web", "typescript", {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test"})
API = Component("api", "apps/api", "python", {"setup": "uv sync", "test": "uv run pytest"})
JOBS = Component("jobs", "jobs", "python", {"test": "uv run pytest"})
WEB_SETUP = Check("web:setup", "pnpm install --frozen-lockfile", "apps/web")
API_SETUP = Check("api:setup", "uv sync", "apps/api")


def test_r2_the_packages_setup_runs_first_then_each_named_components_in_declared_order():
    assert setup_checks("make deps", ["api", "web"], [WEB, API]) == [Check("setup", "make deps"), WEB_SETUP, API_SETUP]


def test_r2_only_the_components_the_item_names_are_set_up():
    assert setup_checks("", ["api"], [WEB, API]) == [API_SETUP]


@pytest.mark.parametrize("names", [[], ["db"]])
def test_r2_an_item_that_names_no_declared_component_gets_every_one_set_up(names):
    assert setup_checks("", names, [WEB, API]) == [WEB_SETUP, API_SETUP]


@pytest.mark.parametrize("command", ["", "  ", "true", " true "])
def test_r2_a_setup_command_that_does_nothing_isnt_run(command):
    quiet = Component("web", "apps/web", "typescript", {"setup": command, "test": "pnpm test"})
    assert setup_checks(command, ["web", "api"], [quiet, API]) == [API_SETUP]


def test_r2_a_component_with_no_setup_command_is_left_out():
    assert setup_checks("", ["jobs", "api"], [API, JOBS]) == [API_SETUP]


def test_r2_a_package_without_components_runs_its_own_setup_as_before():
    assert setup_checks(" uv sync ", [], []) == [Check("setup", "uv sync")]
    assert setup_checks("true", ["web"], []) == [] and setup_checks("", [], []) == []


@given(st.lists(st.sampled_from(["web", "api", "jobs", "db"]), max_size=5))
def test_r2_property_every_setup_is_a_declared_components_in_its_folder_once(names):
    found = setup_checks("", names, [WEB, API, JOBS])
    assert [c.name for c in found] == [n for n in ("web:setup", "api:setup")
                                       if n.split(":")[0] in names or not set(names) & {"web", "api", "jobs"}]
    assert all(c.folder == f"apps/{c.name.split(':')[0]}" for c in found)


# --- the one result `its start` reports for them -------------------------------------------------------------------

def _step(name: str, passed: bool = True, exit_code: int = 0) -> dict:
    return {"name": name, "command": f"run {name}", "exit_code": exit_code, "passed": passed, "output": f"out {name}"}


def test_r2_the_summary_of_passing_steps_passes_and_shows_the_first():
    steps = [_step("setup"), _step("web:setup")]
    assert setup_summary(steps) == {"name": "setup", "command": "run setup", "exit_code": 0, "passed": True,
                                    "output": "out setup", "steps": steps}


def test_r2_the_summary_fails_with_the_first_failed_step():
    steps = [_step("setup"), _step("web:setup", False, 3), _step("api:setup", False, 4)]
    summary = setup_summary(steps)
    assert not summary["passed"] and summary["exit_code"] == 3 and summary["command"] == "run web:setup"
    assert summary["output"] == "out web:setup" and summary["name"] == "setup" and summary["steps"] == steps


def test_r2_the_summary_of_one_step_is_that_step_with_itself_listed():
    step = {**_step("setup"), "sandbox": "off", "duration": 1.5}
    assert setup_summary([step]) == {**step, "steps": [step]}
