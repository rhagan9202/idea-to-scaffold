"""A check that runs Vitest is asked for a JUnit report, which is read back (R5).

First with a stand-in for Vitest's command-line entry point (node only, no network): it records the arguments it was
given and writes a recorded report where it was told to. Then with Vitest itself, where ITS_REAL_TOOLS=1 asks for it."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from idea_to_scaffold.checks import Check, result_findings, run_check
from idea_to_scaffold.gating import _collection_errors

from .real import ACCEPTANCE, real_tools

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node on PATH")
FIXTURES = Path(__file__).resolve().parents[2] / "unit/stacks/fixtures/vitest"
# Stands in for node_modules/vitest/vitest.mjs: what it was run with goes to argv.json, and canned.xml (when there is
# one) to wherever --outputFile.junit says. It exits with the number in exit.txt.
STAND_IN = """import { existsSync, readFileSync, writeFileSync } from "node:fs";
const args = process.argv.slice(2);
writeFileSync("argv.json", JSON.stringify(args));
const out = args.find((arg) => arg.startsWith("--outputFile="));
if (out && existsSync("canned.xml")) writeFileSync(out.slice("--outputFile=".length), readFileSync("canned.xml"));
process.exit(existsSync("exit.txt") ? Number(readFileSync("exit.txt", "utf8")) : 0);
"""
OTHER = 'import { writeFileSync } from "node:fs";\nwriteFileSync("other.json", JSON.stringify(process.argv.slice(2)));\n'
RUN = "node node_modules/vitest/vitest.mjs run"


@pytest.fixture
def stand_in(tmp_path) -> Path:
    root = tmp_path / "my repo"  # a space in the path
    (root / "node_modules/vitest").mkdir(parents=True)
    (root / "node_modules/vitest/vitest.mjs").write_text(STAND_IN, encoding="utf-8")
    (root / "other.mjs").write_text(OTHER, encoding="utf-8")
    shutil.copy(FIXTURES / "passing.xml", root / "canned.xml")
    return root


def _argv(root: Path) -> list[str]:
    return json.loads((root / "argv.json").read_text(encoding="utf-8"))


@needs_node
def test_r5_a_vitest_check_gets_the_reporters_and_its_report_is_read(stand_in):
    result = run_check(Check("test", RUN), stand_in)
    assert result["passed"] and result["exit_code"] == 0, result
    argv = _argv(stand_in)
    assert argv[:3] == ["run", "--reporter=default", "--reporter=junit"]
    assert argv[3].startswith("--outputFile=") and argv[3].endswith("/junit.xml") and len(argv) == 4
    summary = result["results"]
    assert (summary["runner"], summary["report"], summary["tests"], summary["passed"]) == ("vitest", True, 1, 1)
    assert not Path(argv[3].split("=", 1)[1]).parent.exists()  # the report's folder is removed after it is read


@needs_node
def test_r5_the_report_folder_may_have_a_space_in_its_path(stand_in, tmp_path, monkeypatch):
    spaced = tmp_path / "temp files"
    spaced.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spaced))
    result = run_check(Check("test", RUN), stand_in)
    assert result["passed"] and result["results"]["report"] is True, result
    assert "/temp files/" in _argv(stand_in)[3].replace("\\", "/")


@needs_node
def test_r5_held_out_paths_are_left_out_of_the_run(stand_in):
    run_check(Check("test", RUN), stand_in, ignore=["tests/acceptance/T-2.1/"])
    assert _argv(stand_in)[4:] == ["--exclude=tests/acceptance/T-2.1", "--exclude=tests/acceptance/T-2.1/**"]


@needs_node
def test_r5_only_vitest_itself_is_given_the_arguments(stand_in):
    result = run_check(Check("test", f"node other.mjs one && {RUN}"), stand_in)
    assert result["passed"] and result["results"]["report"] is True
    assert json.loads((stand_in / "other.json").read_text()) == ["one"] and len(_argv(stand_in)) == 4


@needs_node
@pytest.mark.parametrize("subcommand", ["list", "init", "bench"])
def test_r5_a_subcommand_that_runs_no_tests_is_left_alone(stand_in, subcommand):
    result = run_check(Check("test", f"node node_modules/vitest/vitest.mjs {subcommand}"), stand_in)
    assert _argv(stand_in) == [subcommand]
    assert result["results"] == {"runner": "vitest", "report": False, "reason": "Vitest wrote no test report"}
    finding, = result_findings([result])
    assert finding["kind"] == "no_test_report"


@needs_node
def test_r5_a_run_that_passes_but_writes_no_report_is_refused(stand_in):
    (stand_in / "canned.xml").unlink()
    result = run_check(Check("test", RUN), stand_in)
    assert result["passed"] and result["results"]["report"] is False
    assert [f["kind"] for f in result_findings([result])] == ["no_test_report"]


@needs_node
def test_r5_a_run_that_exits_0_over_failed_tests_is_refused(stand_in):
    shutil.copy(FIXTURES / "mixed.xml", stand_in / "canned.xml")
    result = run_check(Check("test", RUN), stand_in)
    assert result["passed"] and result["results"]["failed"] == 2
    assert "failures_hidden" in [f["kind"] for f in result_findings([result])]


@needs_node
def test_r5_a_failing_run_keeps_its_exit_code_and_its_report(stand_in):
    shutil.copy(FIXTURES / "import_error.xml", stand_in / "canned.xml")
    (stand_in / "exit.txt").write_text("1")
    result = run_check(Check("test", RUN), stand_in)
    assert not result["passed"] and result["exit_code"] == 1 and result["results"]["errors"] == 1
    assert _collection_errors(result) == 1


@needs_node
def test_r5_a_package_script_that_runs_vitest_is_asked_for_the_report_too(stand_in):
    if shutil.which("npm") is None:
        pytest.skip("needs npm on PATH")
    (stand_in / "package.json").write_text(json.dumps({"scripts": {"test": RUN}}), encoding="utf-8")
    result = run_check(Check("test", "npm test"), stand_in)
    assert result["passed"] and result["results"]["runner"] == "vitest" and result["results"]["passed"] == 1, result


# --- with Vitest itself -------------------------------------------------------------------------------------------

TEST = 'import {{ describe, expect, it, test }} from "vitest";\n\n{body}\n'
MIXED = TEST.format(body=(
    'test("passes", () => {\n  expect(1).toBe(1);\n});\n'
    'test("fails & <odd>", () => {\n  expect(1).toBe(2);\n});\n'
    'test.skip("skipped one", () => {});\ntest.todo("todo one");\n'
    'describe("group", () => {\n  describe("inner", () => {\n    it("nested passes", () => {\n'
    '      expect(true).toBe(true);\n    });\n  });\n  it.skipIf(true)("conditionally skipped", () => {});\n});\n'
    'test("throws", () => {\n  throw new Error("boom\\nsecond line");\n});'))


@pytest.fixture
def repo(installed, tmp_path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(installed, root, symlinks=True)
    return root


def _counts(summary: dict) -> tuple[int, int, int, int, int]:
    return summary["tests"], summary["passed"], summary["failed"], summary["errors"], summary["skipped"]


@real_tools
def test_r5_real_the_skeletons_test_command_is_read(repo):
    result = run_check(Check("test", "pnpm test"), repo)
    assert result["passed"], result
    assert result["results"]["runner"] == "vitest" and _counts(result["results"]) == (1, 1, 0, 0, 0)
    assert result["results"]["files"] == ["tests/smoke.test.ts"] and result_findings([result]) == []


@real_tools
def test_r5_real_vitest_still_writes_what_the_recorded_report_has(repo):
    """The fixture the unit tests read is what Vitest writes today, test for test."""
    (repo / "tests/mix.test.ts").write_text(MIXED)
    result = run_check(Check("test", "pnpm test"), repo)
    from idea_to_scaffold.checks import read_report
    from idea_to_scaffold.stacks import VITEST
    recorded = read_report(FIXTURES / "mixed.xml", VITEST)
    assert not result["passed"] and result["exit_code"] != 0
    assert result["results"] == recorded
    assert "fails & <odd>" in result["output"]  # the usual output is still there beside the report


@real_tools
@pytest.mark.parametrize("output", ['"elsewhere.xml"', '{ junit: "elsewhere.xml" }'])
def test_r5_real_a_config_that_names_its_own_reporters_doesnt_take_the_report_away(repo, output):
    config = repo / "vitest.config.ts"
    config.write_text(config.read_text().replace(
        "  test: {\n", f'  test: {{\n    reporters: ["dot", "junit"],\n    outputFile: {output},\n', 1))
    result = run_check(Check("test", "pnpm test"), repo)
    assert result["passed"] and _counts(result["results"]) == (1, 1, 0, 0, 0), result
    assert not (repo / "elsewhere.xml").exists()


@real_tools
@pytest.mark.parametrize("name, source, why", [
    ("broken", 'import { test } from "vitest";\nimport { nothing } from "../src/missing.js";\n\n'
               'test("never collected", () => {\n  nothing();\n});\n', "Cannot find module"),
    ("empty", "export {};\n", "No test suite found"),
    ("exit", 'import { expect, test } from "vitest";\n\ntest("a", () => {\n  expect(1).toBe(1);\n});\n'
             "process.exit(0);\n", "process.exit unexpectedly called"),
])
def test_r5_real_a_test_file_that_doesnt_load_is_an_error(repo, name, source, why):
    (repo / f"tests/{name}.test.ts").write_text(source)
    result = run_check(Check("test", "pnpm test"), repo)
    assert not result["passed"] and _counts(result["results"]) == (2, 1, 0, 1, 0), result
    assert result["results"]["failed_tests"] == [f"tests/{name}.test.ts"]
    assert result["results"]["failure_messages"][0]["message"].startswith(why)
    assert _collection_errors(result) == 1


@real_tools
def test_r5_real_a_run_that_skips_every_test_passes_for_vitest_and_is_refused_by_the_gate(repo):
    (repo / "tests/smoke.test.ts").write_text('import { test } from "vitest";\n\ntest.skip("only", () => {});\n')
    result = run_check(Check("test", "pnpm test"), repo)
    assert result["passed"] and _counts(result["results"]) == (1, 0, 0, 0, 1)
    assert [f["kind"] for f in result_findings([result])] == ["no_tests_ran"]


@real_tools
def test_r5_real_held_out_tests_of_items_that_arent_done_are_left_out(repo):
    for ident, expected in (("T-1.1", 1), ("T-2.1", 2)):
        held = repo / f"tests/acceptance/{ident}/held.test.ts"
        held.parent.mkdir(parents=True)
        held.write_text(f'import {{ expect, test }} from "vitest";\n\ntest("{ident}", () => {{\n'
                        f"  expect(1).toBe({expected});\n}});\n")
    both = run_check(Check("acceptance", ACCEPTANCE), repo)
    assert not both["passed"] and _counts(both["results"]) == (2, 1, 1, 0, 0)
    one = run_check(Check("acceptance", ACCEPTANCE), repo, ignore=["tests/acceptance/T-2.1/"])
    assert one["passed"] and _counts(one["results"]) == (1, 1, 0, 0, 0), one
    assert one["results"]["files"] == ["tests/acceptance/T-1.1/held.test.ts"]
