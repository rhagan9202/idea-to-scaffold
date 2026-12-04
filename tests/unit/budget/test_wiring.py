"""`gate.time_limit` (R18) where other modules meet it: the gate's settings, what a new scaffold writes, the
settings a step runs with, the verdict of a run out of time, the line a person reads, and what CI shows of a
held-out check that was stopped."""
from __future__ import annotations

import pytest

from idea_to_scaffold import heldout, pipeline, scaffold
from idea_to_scaffold.budget import Budget
from idea_to_scaffold.checks import Settings
from idea_to_scaffold.cli import render
from idea_to_scaffold.gate import Policy
from idea_to_scaffold.package import Package

from .test_budget import Clock

LIMIT = "(gate.time_limit in package.yaml)"


# --- the setting -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("gate, limit", [({"time_limit": 900}, 900.0), ({"time_limit": 0.5}, 0.5), ({}, None),
                                         ({"time_limit": 0}, None), ({"time_limit": "900"}, None),
                                         ({"time_limit": True}, None), ({"timeout": 60}, None)])
def test_r18_the_gates_settings_carry_the_limit(gate, limit):
    assert Policy.of({"gate": gate}, "test").time_limit == limit


@pytest.mark.parametrize("manifest", [{}, {"gate": None}, {"gate": 5}])
def test_r18_a_package_without_gate_settings_has_no_limit(manifest):
    assert Policy.of(manifest, "test").time_limit is None


def test_r18_one_checks_limit_and_the_runs_are_two_settings():
    policy = Policy.of({"gate": {"timeout": 60, "time_limit": 900}}, "test")
    assert policy.run.timeout == 60 and policy.time_limit == 900.0


def test_r18_a_new_scaffold_gives_a_run_fifteen_minutes(plan):
    block = scaffold.gate_block(Package.load(plan))
    assert block.endswith(
        "  # The seconds one gate run may take in all (containers, setup, every check). At the limit the run is stopped\n"
        "  # and fails with a check named time_limit that says where the time went. timeout is one check's limit.\n"
        "  time_limit: 900\n")
    import yaml
    assert Policy.of(yaml.safe_load(block), "test").time_limit == 900.0  # 15 minutes, and it reads back


# --- what a step runs with -------------------------------------------------------------------------------------------

def test_r18_a_steps_settings_are_the_packages_with_the_time_cut_to_what_is_left():
    clock = Clock()
    run = Budget(900.0, clock)
    settings = Settings(env=("TOKEN",), timeout=600, values=(("DB_PORT", "5432"),))
    assert pipeline.capped(settings, run) == settings  # more than its own limit is left
    clock.now += 700
    assert pipeline.capped(settings, run) == Settings(env=("TOKEN",), timeout=200.0, values=(("DB_PORT", "5432"),))
    assert settings.timeout == 600  # the package's own are left as they were
    clock.now += 500
    assert pipeline.capped(settings, run).timeout == 1.0


def test_r18_without_a_limit_a_steps_settings_are_the_packages():
    clock = Clock()
    run = Budget(None, clock)
    clock.now += 10 ** 6
    settings = Settings(env=("TOKEN",), timeout=600, values=(("DB_PORT", "5432"),))
    assert pipeline.capped(settings, run) == settings


# --- the verdict -----------------------------------------------------------------------------------------------------

def test_r18_a_run_out_of_time_is_a_failed_check_after_the_checks_that_ran():
    clock = Clock()
    run = Budget(900.0, clock)
    with run.step("test"):
        clock.now += 900
    ran = [{"name": "test", "command": "pytest", "exit_code": 0, "passed": True, "output": ""}]
    held = {"runs": True, "included": ["T-1.1"]}
    out = pipeline.out_of_time(run, ["lint"], ran, held)
    assert out == {"passed": False, "reason": "check_failed", "message": "time_limit failed", "findings": [],
                   "checks": [*ran, run.exhausted(["lint"])], "held_out": held}
    assert ran == [{"name": "test", "command": "pytest", "exit_code": 0, "passed": True, "output": ""}]
    assert out["checks"][-1]["output"].endswith(": lint didn't run. Where the time went: test 900 s")


def test_r18_a_run_out_of_time_during_a_step_names_the_step():
    clock = Clock()
    run = Budget(900.0, clock)
    out = pipeline.out_of_time(run, [], [], None, stopped="red on parent")
    assert out["checks"] == [run.exhausted([], "red on parent")] and out["held_out"] is None
    assert "red on parent was stopped" in out["checks"][0]["output"]


# --- the line a person reads -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("timing, line", [
    ({"limit": 900.0, "seconds": 569.0, "steps": [{"step": "services", "seconds": 95.3},
                                                 {"step": "setup", "seconds": 61.0},
                                                 {"step": "acceptance", "seconds": 412.4}]},
     "time: 569 s of the 900 s it may take (gate.time_limit): acceptance 412.4 s, services 95.3 s, setup 61 s"),
    ({"limit": None, "seconds": 12.5, "steps": [{"step": "test", "seconds": 2.0}, {"step": "lint", "seconds": 10.5}]},
     "time: 12.5 s: lint 10.5 s, test 2 s"),
    ({"limit": 0.5, "seconds": 0.0, "steps": []}, "time: 0 s of the 0.5 s it may take (gate.time_limit)"),
    ({"limit": None, "seconds": 0.0, "steps": []}, "time: 0 s"),
    ({"limit": None, "seconds": 3.0}, "time: 3 s"),
    ({"limit": 60.0, "seconds": 9.0, "steps": [{"step": "test", "seconds": 3.0}, {"step": "lint", "seconds": 3.0},
                                              {"step": "setup", "seconds": 3.0}]},
     "time: 9 s of the 60 s it may take (gate.time_limit): test 3 s, lint 3 s, setup 3 s"),
])
def test_r18_the_line_says_how_long_the_run_took_and_names_the_longest_step_first(timing, line):
    assert render._timing(timing) == line


# --- what CI shows of a held-out check that was stopped --------------------------------------------------------------

SECRET = "E   assert page == b'Welcome back, Ada'"
HIDDEN = ("[its] the held-out tests failed. Their names and output are hidden, because they hold the expected values: "
          "re-read the item's requirements. The lead sees them with its gate --show-held-out.")


def _acceptance(**more: object) -> dict:
    return {"name": "acceptance", "command": "pnpm exec playwright test", "exit_code": 124, "passed": False, **more}


def test_r18_in_ci_a_held_out_check_the_limit_stopped_says_so_and_hides_what_it_printed():
    note = (f"[its] acceptance was stopped: the gate's run reached its limit of 900 s {LIMIT}. Where the time went: "
            "acceptance 600 s, setup 300 s")
    shown = heldout.redacted(_acceptance(timed_out=True, time_limit=True, output=f"1 failed\n{SECRET}\n\n{note}"),
                             "tests/acceptance/")
    assert shown["output"] == f"{HIDDEN}\n{note}" and shown["held_out_hidden"] and shown["time_limit"] is True
    assert SECRET not in shown["output"]


def test_r18_in_ci_a_held_out_check_stopped_by_its_own_limit_says_that():
    note = ("[its] acceptance ran for more than 600 s; its process tree was killed (gate.timeout in package.yaml sets "
            "the limit)")
    shown = heldout.redacted(_acceptance(timed_out=True, output=f"{SECRET}\n{note}"), "tests/acceptance/")
    assert shown["output"] == f"{HIDDEN}\n{note}"


@pytest.mark.parametrize("more", [{}, {"timed_out": False}])
def test_r18_in_ci_a_held_out_check_that_wasnt_stopped_shows_no_line_of_its_output(more):
    forged = "[its] acceptance was stopped: the expected value is b'Welcome back, Ada'"
    shown = heldout.redacted(_acceptance(**more, exit_code=1, output=f"{SECRET}\n{forged}"), "tests/acceptance/")
    assert shown["output"] == HIDDEN  # a last line that only looks like the gate's is the test's own
