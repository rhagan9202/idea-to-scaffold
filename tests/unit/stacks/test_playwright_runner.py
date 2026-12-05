"""Playwright as a runner `its` reads: which commands run it, how it is asked for a report, and what the report
says (R10).

The reports in fixtures/playwright/ were written by Playwright 1.65.2 itself, for tests in a folder outside the
project as the gate runs them (tests/integration/stacks/test_playwright_report.py checks them against the real
tool)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold import heldout
from idea_to_scaffold.checks import read_report, result_findings
from idea_to_scaffold.package import E2E_ACCEPTANCE
from idea_to_scaffold.stacks import NODE_TEST, PLAYWRIGHT, PLAYWRIGHT_PRELOAD, PYTEST, RUNNERS, VITEST, runner_for

FIXTURES = Path(__file__).parent / "fixtures" / "playwright"
NOWHERE = Path("no-such-folder")


def _summary(name: str) -> dict:
    return read_report(FIXTURES / name, PLAYWRIGHT, Path("/work/repo"))


# --- which commands run Playwright's tests ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "playwright test", E2E_ACCEPTANCE, "cd e2e && pnpm exec playwright test", "npx playwright test --project=chromium",
    "yarn playwright test", "node_modules/.bin/playwright test", ".\\node_modules\\.bin\\playwright.cmd test",
    "node node_modules/@playwright/test/cli.js test", "node node_modules/playwright/cli.js test tests/a.spec.ts",
    "pnpm build && playwright test", "(playwright test)", '"playwright" test', "playwright test; echo done",
    "playwright.exe test", "playwright  test",
])
def test_r10_a_command_that_runs_playwrights_tests_is_its(command):
    assert PLAYWRIGHT.runs(command, NOWHERE) and runner_for(command, NOWHERE) is PLAYWRIGHT


@pytest.mark.parametrize("command", [
    "playwright install", "playwright install --with-deps chromium", "playwright show-report", "playwright",
    "pnpm exec playwright codegen", "playwright-test", "myplaywright test", "playwright testing", "echo playwright",
    "playwright run-server --port 3000", "pnpm test", "playwright --version", "test playwright", "",
    "node node_modules/playwright/cli.js install", "node playwright/cli.json test",
])
def test_r10_a_command_that_only_looks_like_it_isnt(command):
    assert not PLAYWRIGHT.runs(command, NOWHERE)


@pytest.mark.parametrize("command, script", [("pnpm test", "playwright test"), ("npm run test:e2e", "playwright test"),
                                             ("npm t", "pnpm exec playwright test --workers=1")])
def test_r10_a_package_script_that_runs_playwrights_tests_counts(tmp_path, command, script):
    name = "test" if command in ("pnpm test", "npm t") else command.split()[-1]
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {name: script}}), encoding="utf-8")
    assert runner_for(command, tmp_path) is PLAYWRIGHT


def test_r10_a_script_that_runs_another_runner_isnt_playwrights(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run", "e2e": "playwright test"}}))
    assert runner_for("pnpm test", tmp_path) is VITEST
    assert runner_for("pnpm e2e", tmp_path) is None  # only a test script is looked up


def test_r10_each_runner_is_picked_for_its_own_commands_only():
    assert RUNNERS == (PYTEST, NODE_TEST, VITEST, PLAYWRIGHT)
    assert runner_for("uv run pytest", NOWHERE) is PYTEST and runner_for("vitest run", NOWHERE) is VITEST
    assert runner_for("node --test", NOWHERE) is NODE_TEST
    for other in (PYTEST, NODE_TEST, VITEST):
        assert not other.runs("pnpm exec playwright test", NOWHERE)
    assert (PLAYWRIGHT.name, PLAYWRIGHT.label) == ("playwright", "Playwright")


@given(st.text(alphabet=st.characters(blacklist_characters="p"), max_size=30))
def test_r10_a_command_without_the_word_never_runs_playwright(command):
    assert not PLAYWRIGHT.runs(command, NOWHERE)


@given(st.sampled_from(["", " ", "/", "\\", ";", "&&", "|", "(", '"', "'"]), st.sampled_from(["", ".cmd", ".exe"]),
       st.sampled_from(["", " --workers=1", ";", ")", '"', " tests/a.spec.ts"]))
def test_r10_playwright_test_is_found_whatever_stands_around_it(before, suffix, after):
    command = f"playwright{suffix} test{after}"
    assert PLAYWRIGHT.runs(f"x{before}{command}" if before else command, NOWHERE)


# --- asking Playwright for a report --------------------------------------------------------------------------------

def test_r10_prepare_preloads_a_file_beside_the_report_and_says_where_the_report_goes(tmp_path):
    folder = tmp_path / "its report"  # a space in the path
    folder.mkdir()
    env: dict[str, str] = {"NODE_OPTIONS": "--max-old-space-size=1"}
    PLAYWRIGHT.prepare(env, folder / "junit.xml", ["tests/acceptance/T-2.1/"])
    preload = folder / "its-playwright.mjs"
    assert env == {"NODE_OPTIONS": f"--import {preload.as_uri()}",
                   "PLAYWRIGHT_JUNIT_OUTPUT_FILE": str(folder / "junit.xml")}
    assert env["NODE_OPTIONS"].count(" ") == 1 and "%20" in env["NODE_OPTIONS"]  # node splits the variable on spaces
    assert preload.read_bytes() == PLAYWRIGHT_PRELOAD.encode() and b"\r" not in preload.read_bytes()
    assert sorted(p.name for p in folder.iterdir()) == ["its-playwright.mjs"]


def test_r10_the_preload_adds_the_reporters_to_playwrights_test_command_only():
    assert 'process.argv.push("--reporter=list,junit");' in PLAYWRIGHT_PRELOAD  # the list is what a person reads
    assert 'process.argv[2] === "test"' in PLAYWRIGHT_PRELOAD
    assert r"/\/(?:@playwright\/test|playwright)\/cli\.js$/.test(main)" in PLAYWRIGHT_PRELOAD
    assert r'.replace(/\\/g, "/")' in PLAYWRIGHT_PRELOAD  # a Windows path


# --- reading the report ------------------------------------------------------------------------------------------

def test_r10_a_mixed_run_is_counted_test_by_test_and_names_each_failing_test():
    summary = _summary("mixed.xml")
    assert summary["runner"] == "playwright" and summary["report"] is True
    assert {k: summary[k] for k in ("tests", "passed", "failed", "errors", "skipped")} == {
        "tests": 6, "passed": 2, "failed": 1, "errors": 2, "skipped": 1}
    assert summary["failed_tests"] == ["T-1.1/streak.spec.ts > fails & <odd>", "T-1.1/streak.spec.ts > group › throws",
                                       "T-1.1/streak.spec.ts > too slow"]
    assert summary["failure_messages"] == [
        {"test": "T-1.1/streak.spec.ts > fails & <odd>", "message": "the streak"},
        {"test": "T-1.1/streak.spec.ts > group › throws", "message": "boom"},
        {"test": "T-1.1/streak.spec.ts > too slow", "message": "Test timeout of 300ms exceeded."}]
    assert summary["skipped_tests"] == [
        {"id": "T-1.1/streak.spec.ts > skipped", "file": "T-1.1/streak.spec.ts", "reason": ""}]
    assert summary["files"] == ["T-1.1/streak.spec.ts", "T-1.2/smoke.spec.ts"]


def test_r10_a_passing_run_has_only_passes():
    summary = _summary("passing.xml")
    assert (summary["tests"], summary["passed"], summary["failed"], summary["errors"], summary["skipped"]) == (1, 1, 0, 0, 0)
    assert summary["failed_tests"] == [] and summary["files"] == ["T-1.2/smoke.spec.ts"]


def test_r10_a_run_whose_test_file_didnt_load_reports_no_test_at_all():
    # Playwright runs nothing when one file can't be loaded, the other files' tests included
    summary = _summary("load_error.xml")
    assert summary["report"] is True and summary["tests"] == 0 and summary["failed_tests"] == []


def test_r10_windows_paths_and_a_report_without_file_names_are_read(tmp_path):
    report = tmp_path / "junit.xml"
    report.write_text('<testsuites><testsuite><testcase name="a" classname="T-1.1\\a.spec.ts"><failure message="m"/>'
                      '</testcase><testcase name="alone"/></testsuite></testsuites>', encoding="utf-8")
    summary = read_report(report, PLAYWRIGHT)
    assert summary["failed_tests"] == ["T-1.1/a.spec.ts > a"] and summary["files"] == ["T-1.1/a.spec.ts"]
    assert (summary["tests"], summary["passed"]) == (2, 1)


def test_r10_no_report_names_playwright():
    assert read_report(NOWHERE / "junit.xml", PLAYWRIGHT) == {
        "runner": "playwright", "report": False, "reason": "Playwright wrote no test report"}


# --- what the gate makes of it -----------------------------------------------------------------------------------

def _check(summary: dict, **more: object) -> dict:
    return {"name": "acceptance", "command": E2E_ACCEPTANCE, "passed": False, "exit_code": 1,
            "output": "Expected: 2\nReceived: 1", "results": summary, **more}


def _as_in_tree(summary: dict) -> dict:
    from idea_to_scaffold.pipeline import _as_in_tree
    check = _check(summary)
    _as_in_tree(check, Path("/tmp/its-held-out-x"), "tests/acceptance/")
    return check


def test_r10_locally_a_failing_run_names_the_tests_and_whose_they_are():
    check = _as_in_tree(_summary("mixed.xml"))
    assert check["results"]["failed_tests"][0] == "tests/acceptance/T-1.1/streak.spec.ts > fails & <odd>"
    assert heldout.failing_items(check, "tests/acceptance/") == ["T-1.1"]  # not T-1.2, whose test passed
    assert "Expected: 2" in check["output"]


def test_r10_in_ci_only_the_counts_are_left():
    check = _as_in_tree(_summary("mixed.xml"))
    assert heldout.shows_held_out(check, "tests/acceptance/")
    shown = heldout.redacted(check, "tests/acceptance/")
    assert shown["output"].startswith("[its] 3 of 6 held-out test(s) of T-1.1 failed. Their names and output are hidden")
    assert shown["results"] == {"runner": "playwright", "report": True, "tests": 6, "passed": 2, "failed": 1,
                                "errors": 2, "skipped": 1}
    text = json.dumps(shown)
    for secret in ("streak.spec.ts", "fails &", "the streak", "Expected: 2", "too slow"):
        assert secret not in text, secret


def test_r10_in_ci_a_run_that_loaded_no_test_doesnt_say_zero_of_zero():
    shown = heldout.redacted(_check(_summary("load_error.xml")), "tests/acceptance/")
    assert shown["output"].startswith("[its] the held-out tests failed. Their names and output are hidden")
    assert shown["results"]["tests"] == 0


def test_r10_a_pass_with_no_report_is_refused_and_names_playwright():
    passed = {"name": "acceptance", "command": E2E_ACCEPTANCE, "passed": True, "exit_code": 0, "output": "",
              "results": read_report(NOWHERE / "junit.xml", PLAYWRIGHT)}
    finding, = result_findings([passed])
    assert finding["kind"] == "no_test_report" and "Playwright" in finding["message"]


def test_r10_a_pass_whose_report_shows_failures_is_refused():
    passed = {"name": "acceptance", "command": E2E_ACCEPTANCE, "passed": True, "exit_code": 0, "output": "",
              "results": _summary("mixed.xml")}
    assert "failures_hidden" in [f["kind"] for f in result_findings([passed])]


def test_r10_a_clean_pass_has_no_findings():
    passed = {"name": "acceptance", "command": E2E_ACCEPTANCE, "passed": True, "exit_code": 0, "output": "",
              "results": _summary("passing.xml")}
    assert result_findings([passed]) == []
