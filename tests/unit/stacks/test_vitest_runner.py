"""Vitest as a runner `its` reads: which commands run it, how it is asked for a report, and what the report says (R5).

The reports in fixtures/vitest/ were written by Vitest 5.1.2 itself (tests/integration/stacks/ checks them against
the real tool)."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.checks import read_report, result_findings
from idea_to_scaffold.gating import _collection_errors
from idea_to_scaffold.stacks import NODE_TEST, PYTEST, RUNNERS, VITEST, _as_error, runner_for, script_for

FIXTURES = Path(__file__).parent / "fixtures" / "vitest"
NOWHERE = Path("no-such-folder")


def _summary(name: str) -> dict:
    return read_report(FIXTURES / name, VITEST, Path("/work/repo"))


def _scripts(folder: Path, **scripts: str) -> Path:
    (folder / "package.json").write_text(json.dumps({"scripts": scripts}), encoding="utf-8")
    return folder


# --- which commands run Vitest ----------------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "vitest", "vitest run", "pnpm exec vitest run --config vitest.acceptance.config.ts", "npx vitest", "yarn vitest run",
    "node_modules/.bin/vitest run", "./node_modules/.bin/vitest", ".\\node_modules\\.bin\\vitest.cmd run",
    "node node_modules/vitest/vitest.mjs run", "pnpm typecheck && vitest run", "(vitest run)", '"vitest" run',
    "vitest run; echo done", "vitest.exe run",
])
def test_r5_a_command_that_names_vitest_runs_it(command):
    assert VITEST.runs(command, NOWHERE) and runner_for(command, NOWHERE) is VITEST


@pytest.mark.parametrize("command", [
    "pnpm test", "npm test", "vitestx run", "my-vitest run", "vitest-ui", "cat vitest.config.ts", "echo novitest",
    "pnpm lint", "uv run pytest", "node --test", "", "vitests",
])
def test_r5_a_command_that_only_looks_like_it_doesnt(command):
    assert not VITEST.runs(command, NOWHERE)


@pytest.mark.parametrize("command, script", [
    ("pnpm test", "test"), ("npm test", "test"), ("npm t", "test"), ("yarn test", "test"), ("npm run test", "test"),
    ("pnpm run test:unit", "test:unit"), ("pnpm typecheck && pnpm test", "test"),
])
def test_r5_a_package_script_that_runs_vitest_counts(tmp_path, command, script):
    _scripts(tmp_path, **{script: "vitest run", "other": "node --test"})
    assert script_for(command, tmp_path) == "vitest run"
    assert VITEST.runs(command, tmp_path) and runner_for(command, tmp_path) is VITEST
    assert not NODE_TEST.runs(command, tmp_path)


def test_r5_a_script_that_runs_another_runner_or_isnt_there_doesnt_count(tmp_path):
    _scripts(tmp_path, test="node --test tests/", lint="vitest run")
    assert not VITEST.runs("pnpm test", tmp_path) and runner_for("pnpm test", tmp_path) is NODE_TEST
    assert not VITEST.runs("pnpm lint", tmp_path)  # only test scripts are looked up
    assert script_for("pnpm test:unit", tmp_path) == "" and script_for("pnpm lint", tmp_path) == ""
    assert script_for("pnpm test", tmp_path / "missing") == ""
    (tmp_path / "package.json").write_text("{not json", encoding="utf-8")
    assert script_for("pnpm test", tmp_path) == "" and not VITEST.runs("pnpm test", tmp_path)


def test_r5_each_runner_is_picked_for_its_own_commands_only():
    assert RUNNERS[:3] == (PYTEST, NODE_TEST, VITEST)
    assert runner_for("uv run pytest", NOWHERE) is PYTEST and runner_for("node --test", NOWHERE) is NODE_TEST
    assert runner_for("pnpm lint", NOWHERE) is None
    assert (VITEST.name, VITEST.label) == ("vitest", "Vitest") and "killed" in VITEST.early_exit


@given(st.text().filter(lambda text: "vitest" not in text))
def test_r5_a_command_without_the_word_never_runs_vitest(command):
    assert not VITEST.runs(command, NOWHERE)


@given(st.sampled_from(["", " ", ";", "&&", "|", "(", "/", "\\", '"', "'"]),
       st.sampled_from(["", ".cmd", ".exe", ".mjs"]), st.sampled_from(["", " run", ";", ")", '"', " --run"]))
def test_r5_vitest_is_found_whatever_stands_around_it(before, suffix, after):
    assert VITEST.runs(f"x{before}vitest{suffix}{after}" if before else f"vitest{suffix}{after}", NOWHERE)


# --- asking Vitest for a report ---------------------------------------------------------------------------------

def test_r5_prepare_preloads_a_file_beside_the_report_that_adds_the_reporters(tmp_path):
    folder = tmp_path / "its report"  # a space in the path
    folder.mkdir()
    env: dict[str, str] = {"NODE_OPTIONS": "--max-old-space-size=1"}
    VITEST.prepare(env, folder / "junit.xml", [])
    preload = folder / "its-vitest.mjs"
    assert env == {"NODE_OPTIONS": f"--import {preload.as_uri()}"}
    assert env["NODE_OPTIONS"].count(" ") == 1 and "%20" in env["NODE_OPTIONS"]  # node splits the variable on spaces
    text = preload.read_text(encoding="utf-8")
    assert f'"--outputFile=" + {json.dumps((folder / "junit.xml").as_posix())},' in text
    assert '"--reporter=default", "--reporter=junit"' in text and "...[].map(" in text
    assert '["list", "init", "bench"].includes(process.argv[2])' in text and "\r" not in text


def test_r5_prepare_leaves_out_each_held_out_path_as_a_folder_and_as_what_is_in_it(tmp_path):
    env: dict[str, str] = {}
    VITEST.prepare(env, tmp_path / "junit.xml", ["tests/acceptance/T-2.1/", "tests/acceptance/T-2.2"])
    text = (tmp_path / "its-vitest.mjs").read_text(encoding="utf-8")
    assert ('...["tests/acceptance/T-2.1", "tests/acceptance/T-2.1/**", "tests/acceptance/T-2.2", '
            '"tests/acceptance/T-2.2/**"].map((path) => "--exclude=" + path)') in text


# --- reading the report ------------------------------------------------------------------------------------------

def test_r5_a_mixed_run_is_counted_test_by_test():
    summary = _summary("mixed.xml")
    assert summary["runner"] == "vitest" and summary["report"] is True
    assert {k: summary[k] for k in ("tests", "passed", "failed", "errors", "skipped")} == {
        "tests": 8, "passed": 3, "failed": 2, "errors": 0, "skipped": 3}
    assert summary["failed_tests"] == ["tests/mix.test.ts > fails & <odd>", "tests/mix.test.ts > throws"]
    assert summary["failure_messages"] == [
        {"test": "tests/mix.test.ts > fails & <odd>", "message": "expected 1 to be 2 // Object.is equality"},
        {"test": "tests/mix.test.ts > throws", "message": "boom second line"}]  # XML reads a line break in an attribute as a space
    assert summary["skipped_tests"] == [
        {"id": "tests/mix.test.ts > skipped one", "file": "tests/mix.test.ts", "reason": ""},
        {"id": "tests/mix.test.ts > todo one", "file": "tests/mix.test.ts", "reason": ""},
        {"id": "tests/mix.test.ts > group > conditionally skipped", "file": "tests/mix.test.ts", "reason": ""}]
    assert summary["files"] == ["tests/mix.test.ts", "tests/smoke.test.ts"]


def test_r5_a_passing_run_has_only_passes():
    summary = _summary("passing.xml")
    assert (summary["tests"], summary["passed"], summary["failed"], summary["errors"], summary["skipped"]) == (1, 1, 0, 0, 0)
    assert summary["failed_tests"] == [] and summary["files"] == ["tests/smoke.test.ts"]


@pytest.mark.parametrize("fixture, file, why", [
    ("import_error.xml", "tests/sub/broken.test.ts", "Cannot find module '../../src/missing.js' imported from"),
    ("no_tests_in_file.xml", "tests/empty.test.ts", "No test suite found in file"),
    ("process_exit.xml", "tests/exit.test.ts", 'process.exit unexpectedly called with "0"'),
])
def test_r5_a_test_file_that_didnt_load_is_an_error_not_a_failed_test(fixture, file, why):
    summary = _summary(fixture)
    assert (summary["tests"], summary["passed"], summary["failed"], summary["errors"]) == (2, 1, 0, 1)
    assert summary["failed_tests"] == [file]
    assert summary["failure_messages"][0]["test"] == file and summary["failure_messages"][0]["message"].startswith(why)
    # red on parent reads this as "couldn't be collected", as it reads pytest's collection errors
    assert _collection_errors({"results": summary}) == 1


def test_r5_real_failures_arent_collection_errors():
    assert _collection_errors({"results": _summary("mixed.xml")}) == 0


def test_r5_marking_a_file_as_an_error_leaves_the_report_as_it_was():
    case = ET.fromstring('<testcase classname="a.test.ts" name="a.test.ts" time="0">'
                         '<failure message="m" type="Error">text</failure><system-out>out</system-out></testcase>')
    shown = _as_error(case)
    assert [child.tag for child in case] == ["failure", "system-out"]
    assert [child.tag for child in shown] == ["error", "system-out"] and shown.attrib == case.attrib
    assert shown.find("error").attrib == {"message": "m", "type": "Error"} and shown.find("error").text == "text"
    assert shown.find("system-out").text == "out"


def test_r5_windows_paths_and_a_report_without_file_names_are_read():
    root = ET.fromstring(
        '<testsuites><testsuite>'
        '<testcase classname="tests\\a.test.ts" name="one"/>'
        '<testcase classname="tests\\b.test.ts" name="tests\\b.test.ts"><failure message="no"/></testcase>'
        '<testcase name="bare"/>'
        '<testcase classname="" name=""><failure message="odd"/></testcase>'
        '</testsuite></testsuites>')
    cases = list(VITEST.cases(root))
    assert [(ident, file) for ident, file, _ in cases] == [
        ("tests/a.test.ts > one", "tests/a.test.ts"), ("tests/b.test.ts", "tests/b.test.ts"), ("bare", ""), ("", "")]
    assert [[child.tag for child in case] for _, _, case in cases] == [[], ["error"], [], ["failure"]]


# --- what the gate makes of it -----------------------------------------------------------------------------------

def _passed(fixture: str | None, name: str = "test") -> dict:
    results = _summary(fixture) if fixture else read_report(FIXTURES / "missing.xml", VITEST)
    return {"name": name, "command": "pnpm test", "exit_code": 0, "passed": True, "results": results}


def test_r5_a_pass_with_no_report_is_refused_and_names_vitest():
    finding, = result_findings([_passed(None)])
    assert finding["kind"] == "no_test_report"
    assert "ran Vitest and exited 0, but Vitest wrote no test report" in finding["message"]
    assert "the Vitest process being killed by the code under test" in finding["message"]


def test_r5_a_pass_whose_report_shows_failures_is_refused():
    finding, = [f for f in result_findings([_passed("mixed.xml")]) if f["kind"] == "failures_hidden"]
    assert finding["tests"] == ["tests/mix.test.ts > fails & <odd>", "tests/mix.test.ts > throws"]
    assert "Vitest reported 2 failed and 0 errored test(s)" in finding["message"]


def test_r5_a_pass_that_skipped_every_test_is_refused():
    finding, = result_findings([_passed("all_skipped.xml")])
    assert finding["kind"] == "no_tests_ran" and "skipped every test it collected (1)" in finding["message"]


def test_r5_skips_count_in_the_verify_command_and_in_test_files_the_branch_changed():
    assert not [f for f in result_findings([_passed("mixed.xml")]) if f["kind"] == "tests_skipped"]
    by_file, = [f for f in result_findings([_passed("mixed.xml")], {"apps/web/tests/mix.test.ts"})
                if f["kind"] == "tests_skipped"]
    assert by_file["tests"][0] == "tests/mix.test.ts > skipped one" and len(by_file["tests"]) == 3
    verify, = [f for f in result_findings([_passed("mixed.xml", "verify")]) if f["kind"] == "tests_skipped"]
    assert len(verify["tests"]) == 3 and "it was meant to run" in verify["message"]


def test_r5_a_clean_pass_has_no_findings():
    assert result_findings([_passed("passing.xml")]) == []
