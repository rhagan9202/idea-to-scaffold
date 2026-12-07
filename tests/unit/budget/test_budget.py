"""The time one gate run may take (`gate.time_limit`, R18): reading the setting, what each step is given, when the
run is out of time, and what it then says. The clock is the test's own."""
from __future__ import annotations

import math
import time

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from idea_to_scaffold import budget
from idea_to_scaffold.budget import Budget


class Clock:
    """Time that moves when the test says."""
    def __init__(self, now: float = 5000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


# --- the setting ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, seconds", [(900, 900.0), (0.5, 0.5), (1, 1.0), (1e9, 1e9), (0.001, 0.001)])
def test_r18_a_number_above_zero_is_the_limit_in_seconds(value, seconds):
    parsed = budget.parse(value)
    assert parsed == seconds and type(parsed) is float
    assert budget.problem(value) is None


@pytest.mark.parametrize("value", [None, 0, 0.0, -1, -0.5, True, False, "900", "15m", [900], {"seconds": 900},
                                   float("nan"), float("inf"), float("-inf"), 10 ** 400, -(10 ** 400)])
def test_r18_anything_else_is_no_limit(value):
    assert budget.parse(value) is None


def test_r18_a_limit_that_isnt_set_is_not_a_problem():
    assert budget.problem(None) is None


@pytest.mark.parametrize("value, says", [
    (0, "gate.time_limit must be a number of seconds above 0, not 0"),
    (0.0, "gate.time_limit must be a number of seconds above 0, not 0"),
    (-15, "gate.time_limit must be a number of seconds above 0, not -15"),
    (-0.5, "gate.time_limit must be a number of seconds above 0, not -0.5"),
    (float("nan"), "gate.time_limit must be a number of seconds above 0, not nan"),
    (float("inf"), "gate.time_limit must be a number of seconds above 0, not inf"),
    (10 ** 400, "gate.time_limit must be a number of seconds above 0, not a number that large"),
    ("900", "gate.time_limit must be a number of seconds, not str"),
    (True, "gate.time_limit must be a number of seconds, not bool"),
    (False, "gate.time_limit must be a number of seconds, not bool"),
    ([900], "gate.time_limit must be a number of seconds, not list"),
    ({"seconds": 900}, "gate.time_limit must be a number of seconds, not dict"),
])
def test_r18_a_limit_that_cant_be_one_is_named_with_what_was_written(value, says):
    assert budget.problem(value) == says


ANYTHING = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True, allow_infinity=True),
                     st.text(max_size=8), st.lists(st.integers(), max_size=2),
                     st.dictionaries(st.text(max_size=3), st.integers(), max_size=2))


@given(ANYTHING)
@example(2**53 + 1)  # no float holds it exactly: the limit is the nearest one
def test_r18_whatever_is_written_is_a_limit_or_a_problem_never_both_and_never_an_error(value):
    parsed, problem = budget.parse(value), budget.problem(value)
    if value is None:
        assert parsed is None and problem is None
    else:
        assert (parsed is None) != (problem is None)
    if parsed is not None:
        assert math.isfinite(parsed) and parsed > 0 and parsed == float(value)  # an int above 2**53 is rounded
    if problem is not None:
        assert problem.startswith("gate.time_limit must be a number of seconds")


# --- the time a run has --------------------------------------------------------------------------------------------

def test_r18_a_run_starts_with_all_of_its_time(clock):
    run = Budget(900.0, clock)
    assert run.spent() == 0.0 and run.left() == 900.0 and not run.over()


def test_r18_time_spent_is_counted_from_when_the_run_began(clock):
    run = Budget(900.0, clock)
    clock.now += 340.5
    assert run.spent() == 340.5 and run.left() == 559.5 and not run.over()


def test_r18_the_run_is_over_at_its_limit_not_a_moment_before(clock):
    run = Budget(900.0, clock)
    clock.now += 899.75
    assert not run.over() and run.left() == 0.25
    clock.now += 0.25
    assert run.over() and run.left() == 0.0
    clock.now += 1000
    assert run.over() and run.left() == 0.0  # never below nothing


def test_r18_without_a_limit_a_run_is_never_over(clock):
    run = Budget(None, clock)
    clock.now += 10 ** 9
    assert not run.over() and run.left() is None and run.spent() == 10 ** 9


def test_r18_a_run_keeps_time_with_the_machines_steady_clock_unless_told_otherwise():
    run = Budget()
    assert run.clock is time.monotonic and run.limit is None and run.steps == []
    assert 0 <= run.spent() < 60


def test_r18_two_runs_dont_share_their_steps(clock):
    one, two = Budget(None, clock), Budget(None, clock)
    with one.step("setup"):
        pass
    assert two.steps == [] and one.steps == [("setup", 0.0)]


# --- what a step is given ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("spent, own, given_", [
    (0, 600, 600),        # its own limit, when more than that is left
    (300, 600, 600),      # exactly what is left
    (300.5, 600, 599.5),  # what is left, when that is less
    (899, 600, 1.0),      # a second is left
    (899.5, 600, 1.0),    # less than a second is left: it starts all the same, and is stopped
    (900, 600, 1.0),      # none is left
    (5000, 600, 1.0),
    (899.5, 0.25, 0.25),  # never more than its own limit, however short
])
def test_r18_a_step_gets_its_own_limit_or_what_is_left_of_the_runs(clock, spent, own, given_):
    run = Budget(900.0, clock)
    clock.now += spent
    assert run.allow(own) == given_


def test_r18_without_a_limit_a_step_keeps_its_own(clock):
    run = Budget(None, clock)
    clock.now += 10 ** 6
    assert run.allow(600) == 600 and run.allow(0.25) == 0.25


@given(limit=st.floats(min_value=0.001, max_value=1e7), spent=st.floats(min_value=0, max_value=1e8),
       own=st.floats(min_value=0.001, max_value=1e7))
def test_r18_a_step_is_never_given_more_than_its_own_limit_nor_less_than_a_second_of_it(limit, spent, own):
    clock = Clock()
    run = Budget(limit, clock)
    clock.now += spent
    allowed = run.allow(own)
    assert min(own, budget.LEAST) <= allowed <= own
    left = max(0.0, limit - run.spent())
    if left >= own:
        assert allowed == own
    elif left >= budget.LEAST:
        assert allowed == left


# --- where the time went -------------------------------------------------------------------------------------------

def _ran(run: Budget, clock: Clock, *steps: tuple[str, float]) -> None:
    for name, seconds in steps:
        with run.step(name):
            clock.now += seconds


def test_r18_each_step_is_timed_in_the_order_it_ran(clock):
    run = Budget(900.0, clock)
    clock.now += 3  # between steps: counted for the run, in no step
    _ran(run, clock, ("services", 95.25), ("setup", 61), ("test", 0))
    assert run.steps == [("services", 95.25), ("setup", 61.0), ("test", 0.0)]
    assert run.spent() == 159.25


def test_r18_a_step_that_breaks_is_timed_too_and_still_breaks(clock):
    run = Budget(900.0, clock)
    with pytest.raises(KeyError, match="docker"), run.step("services"):
        clock.now += 12
        raise KeyError("docker")
    assert run.steps == [("services", 12.0)]


def test_r18_the_report_has_the_limit_the_runs_seconds_and_each_steps(clock):
    run = Budget(900.0, clock)
    _ran(run, clock, ("services", 95.26), ("setup", 61.04), ("acceptance", 412.449))
    clock.now += 0.3
    assert run.report() == {"limit": 900.0, "seconds": 569.0, "steps": [
        {"step": "services", "seconds": 95.3}, {"step": "setup", "seconds": 61.0},
        {"step": "acceptance", "seconds": 412.4}]}


def test_r18_a_run_without_a_limit_reports_its_time_all_the_same(clock):
    run = Budget(None, clock)
    assert run.report() == {"limit": None, "seconds": 0.0, "steps": []}
    _ran(run, clock, ("test", 2.25))
    assert run.report() == {"limit": None, "seconds": 2.2 if round(2.25, 1) == 2.2 else 2.3,
                            "steps": [{"step": "test", "seconds": round(2.25, 1)}]}


def test_r18_the_breakdown_names_the_longest_step_first(clock):
    run = Budget(900.0, clock)
    _ran(run, clock, ("services", 95.4), ("setup", 61), ("acceptance", 412.6), ("lint", 3))
    assert run.breakdown() == "acceptance 413 s, services 95 s, setup 61 s, lint 3 s"


def test_r18_steps_that_took_as_long_stay_in_the_order_they_ran(clock):
    run = Budget(900.0, clock)
    _ran(run, clock, ("test", 5), ("lint", 5), ("setup", 9), ("typecheck", 5))
    assert run.breakdown() == "setup 9 s, test 5 s, lint 5 s, typecheck 5 s"


def test_r18_a_run_stopped_before_any_step_says_so(clock):
    assert Budget(900.0, clock).breakdown() == "no step ran"


# --- the run is out of time ----------------------------------------------------------------------------------------

def test_r18_out_of_time_is_a_failed_check_that_names_what_didnt_run_and_where_the_time_went(clock):
    run = Budget(900.0, clock)
    _ran(run, clock, ("services", 95), ("setup", 61), ("test", 745))
    assert run.exhausted(["lint", "acceptance"]) == {
        "name": "time_limit", "command": "", "exit_code": 124, "passed": False, "timed_out": True,
        "output": "[its] the gate's run reached its limit of 900 s (gate.time_limit in package.yaml): lint, acceptance "
                  "didn't run. Where the time went: test 745 s, services 95 s, setup 61 s"}


def test_r18_out_of_time_while_a_step_with_no_check_of_its_own_ran_names_that_step(clock):
    run = Budget(60.5, clock)
    _ran(run, clock, ("test", 20), ("red on parent", 41))
    assert run.exhausted([], "red on parent")["output"] == (
        "[its] the gate's run reached its limit of 60.5 s (gate.time_limit in package.yaml): red on parent was "
        "stopped. Where the time went: red on parent 41 s, test 20 s")
    assert run.exhausted(["strength"], "red on parent")["output"].split(": ", 1)[1].startswith(
        "red on parent was stopped and strength didn't run. Where")


def test_r18_out_of_time_with_nothing_left_to_run_says_that(clock):
    run = Budget(900.0, clock)
    assert run.exhausted([])["output"] == (
        "[its] the gate's run reached its limit of 900 s (gate.time_limit in package.yaml): nothing was left to "
        "run. Where the time went: no step ran")


def test_r18_the_checks_name_and_exit_code_are_the_ones_other_modules_read():
    assert budget.CHECK == "time_limit" and budget.EXIT_CODE == 124 and budget.LEAST == 1.0
    from idea_to_scaffold import checks
    assert budget.EXIT_CODE == checks.TIMED_OUT  # what any check that ran out of time reports


# --- a check the run's limit stopped -------------------------------------------------------------------------------

KILLED = "[its] acceptance ran for more than 120 s; its process tree was killed (gate.timeout in package.yaml sets the limit)"


def _timed_out(output: str | None = "3 passed\n" + KILLED) -> dict[str, object]:
    return {"name": "acceptance", "command": "pnpm exec playwright test", "exit_code": 124, "passed": False,
            "timed_out": True, "output": output}


def test_r18_a_check_stopped_because_the_run_was_out_of_time_says_that_not_its_own_limit(clock):
    run = Budget(900.0, clock)
    _ran(run, clock, ("setup", 780), ("acceptance", 120))
    stopped = run.stopped(_timed_out())
    assert stopped == {**_timed_out(), "time_limit": True, "output": (
        "3 passed\n[its] acceptance was stopped: the gate's run reached its limit of 900 s (gate.time_limit in "
        "package.yaml). Where the time went: setup 780 s, acceptance 120 s")}


def test_r18_a_check_that_ran_out_of_its_own_time_with_run_time_to_spare_is_left_as_it_is(clock):
    run = Budget(900.0, clock)
    _ran(run, clock, ("acceptance", 120))
    result = _timed_out()
    assert run.stopped(result) is result and "time_limit" not in result


def test_r18_a_check_that_failed_as_the_run_ended_but_wasnt_stopped_is_left_as_it_is(clock):
    run = Budget(900.0, clock)
    _ran(run, clock, ("acceptance", 900))
    result = {"name": "acceptance", "command": "x", "exit_code": 1, "passed": False, "output": "1 failed"}
    assert run.stopped(result) is result
    passed = {"name": "lint", "command": "x", "exit_code": 0, "passed": True, "output": "", "timed_out": False}
    assert run.stopped(passed) is passed


def test_r18_without_a_limit_no_check_is_ever_said_to_be_stopped_by_it(clock):
    run = Budget(None, clock)
    _ran(run, clock, ("acceptance", 10 ** 6))
    result = _timed_out()
    assert run.stopped(result) is result


@pytest.mark.parametrize("output, kept", [
    ("", ""),
    (None, ""),
    ("line one\nline two", "line one\nline two\n"),  # no note of its own at the end: everything is kept
    (KILLED, ""),                                      # only the note: it is replaced
    ("[its] app: web is ready\nmore\n" + KILLED, "[its] app: web is ready\nmore\n"),  # only the last line goes
    ("out\n[its] in the middle\nend", "out\n[its] in the middle\nend\n"),
])
def test_r18_the_note_takes_the_place_of_the_checks_own_last_note_and_nothing_else(clock, output, kept):
    run = Budget(10.0, clock)
    _ran(run, clock, ("acceptance", 10))
    stopped = run.stopped(_timed_out(output))
    assert stopped["output"] == kept + (
        "[its] acceptance was stopped: the gate's run reached its limit of 10 s (gate.time_limit in package.yaml). "
        "Where the time went: acceptance 10 s")
