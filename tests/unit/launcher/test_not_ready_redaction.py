"""What an agent may see of a held-out check whose app never got ready (R9, R8): that it didn't, and no more."""
from __future__ import annotations

from idea_to_scaffold import heldout

NOT_READY = {"name": "acceptance", "command": "pnpm exec playwright test", "exit_code": 69, "passed": False,
             "output": "[its] app: web ended before it was ready (exit code 3)\n[its] app: what web printed:\nboom",
             "app": ["api", "web"], "app_not_ready": True, "sandbox": "on"}


def test_r9_a_check_whose_app_never_got_ready_may_still_show_held_out_tests():
    # the launcher's exit code is all that says so, and a test process can end with it after printing the tests
    assert heldout.shows_held_out(NOT_READY, "tests/acceptance")
    assert not heldout.shows_held_out({**NOT_READY, "passed": True}, "tests/acceptance")


def test_r9_redacted_it_says_the_app_never_got_ready_and_names_the_programs():
    out = heldout.redacted(NOT_READY, "tests/acceptance")
    assert out["output"] == ("[its] the app (api, web) never got ready, so no held-out test ran. What it printed is "
                             "hidden with the tests' output: start it with the commands in gate.app to see why. The "
                             "lead sees it with its gate --show-held-out.")
    assert out["held_out_hidden"] is True and "boom" not in str(out)
    assert {k: out[k] for k in NOT_READY if k != "output"} == {k: v for k, v in NOT_READY.items() if k != "output"}
    assert "results" not in out


def test_r9_redacted_it_keeps_the_counts_of_a_report_and_drops_the_names():
    check = {**NOT_READY, "results": {"runner": "pytest", "report": True, "tests": 2, "failed": 1,
                                      "failed_tests": ["tests/acceptance/T-1/test_x.py::test_secret"]}}
    out = heldout.redacted(check, "tests/acceptance")
    assert out["results"] == {"runner": "pytest", "report": True, "tests": 2, "failed": 1}
    assert out["output"].startswith("[its] the app (api, web) never got ready")


def test_r9_redacted_a_check_without_programs_named_still_reads():
    out = heldout.redacted({k: v for k, v in NOT_READY.items() if k != "app"}, "tests/acceptance")
    assert out["output"].startswith("[its] the app () never got ready, so no held-out test ran.")


def test_r9_a_failing_held_out_check_with_an_app_that_was_ready_is_redacted_as_any_other():
    check = {**NOT_READY, "exit_code": 1, "output": "expected 4217"}
    del check["app_not_ready"]
    out = heldout.redacted(check, "tests/acceptance")
    assert out["output"].startswith("[its] the held-out tests failed. Their names and output are hidden")
    assert out["held_out_hidden"] is True and "4217" not in str(out)
