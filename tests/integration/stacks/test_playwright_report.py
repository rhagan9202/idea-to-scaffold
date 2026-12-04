"""A check that runs Playwright's tests is asked for a JUnit report, which is read back (R10).

First with a stand-in for Playwright's command-line entry point (node only, no network): it records what it was
given and writes a recorded report where it was told to. Then with Playwright itself, where ITS_REAL_TOOLS=1 asks
for it: the fixtures the unit tests read are what it really writes."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from idea_to_scaffold import heldout
from idea_to_scaffold.checks import Check, result_findings, run_check
from idea_to_scaffold.package import E2E_ACCEPTANCE
from idea_to_scaffold.scaffold import scaffold

from .real import real_tools, run
from .test_fullstack_end_to_end import fullstack_plan  # noqa: F401 - fixture

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node on PATH")
FIXTURES = Path(__file__).resolve().parents[2] / "unit/stacks/fixtures/playwright"
# Stands in for node_modules/@playwright/test/cli.js: what it was run with goes to argv.json, and canned.xml (when
# there is one) to wherever PLAYWRIGHT_JUNIT_OUTPUT_FILE says when the junit reporter is asked for. It exits with the number in exit.txt.
STAND_IN = """const { existsSync, readFileSync, writeFileSync } = require("node:fs");
writeFileSync("argv.json", JSON.stringify(process.argv.slice(2)));
const out = process.env.PLAYWRIGHT_JUNIT_OUTPUT_FILE;
writeFileSync("out.json", JSON.stringify(out || null));
const junit = process.argv.some((arg) => arg.startsWith("--reporter=") && arg.includes("junit"));
if (junit && out && existsSync("canned.xml")) writeFileSync(out, readFileSync("canned.xml"));
process.exit(existsSync("exit.txt") ? Number(readFileSync("exit.txt", "utf8")) : 0);
"""
OTHER = 'require("node:fs").writeFileSync("other.json", JSON.stringify(process.argv.slice(2)));\n'
RUN = "node node_modules/@playwright/test/cli.js test"


@pytest.fixture
def stand_in(tmp_path) -> Path:
    root = tmp_path / "my repo"  # a space in the path
    (root / "node_modules/@playwright/test").mkdir(parents=True)
    (root / "node_modules/@playwright/test/cli.js").write_text(STAND_IN, encoding="utf-8")
    (root / "other.js").write_text(OTHER, encoding="utf-8")
    shutil.copy(FIXTURES / "passing.xml", root / "canned.xml")
    return root


def _argv(root: Path) -> list[str]:
    return json.loads((root / "argv.json").read_text(encoding="utf-8"))


@needs_node
def test_r10_a_playwright_check_gets_the_reporters_and_its_report_is_read(stand_in):
    result = run_check(Check("acceptance", RUN), stand_in)
    assert result["passed"] and result["exit_code"] == 0, result
    assert _argv(stand_in) == ["test", "--reporter=list,junit"]
    summary = result["results"]
    assert (summary["runner"], summary["report"], summary["tests"], summary["passed"]) == ("playwright", True, 1, 1)
    out = Path(json.loads((stand_in / "out.json").read_text()))
    assert out.name == "junit.xml" and not out.parent.exists()  # the report's folder is removed after it is read


@needs_node
def test_r10_the_report_folder_may_have_a_space_in_its_path(stand_in, tmp_path, monkeypatch):
    spaced = tmp_path / "temp files"
    spaced.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spaced))
    result = run_check(Check("acceptance", RUN), stand_in)
    assert result["passed"] and result["results"]["report"] is True, result
    assert "/temp files/" in json.loads((stand_in / "out.json").read_text()).replace("\\", "/")


@needs_node
def test_r10_only_playwrights_test_command_is_given_the_reporters(stand_in):
    result = run_check(Check("acceptance", f"node other.js one && {RUN} --workers=1"), stand_in)
    assert result["passed"] and result["results"]["report"] is True
    assert json.loads((stand_in / "other.json").read_text()) == ["one"]
    assert _argv(stand_in) == ["test", "--workers=1", "--reporter=list,junit"]


@needs_node
@pytest.mark.parametrize("subcommand", ["install", "show-report", "--version"])
def test_r10_a_subcommand_that_runs_no_tests_is_left_alone(stand_in, subcommand):
    # the command names `playwright test` so the check is Playwright's, but what runs first is another subcommand
    command = f"node node_modules/@playwright/test/cli.js {subcommand} && echo playwright test"
    result = run_check(Check("acceptance", command), stand_in)
    assert _argv(stand_in) == [subcommand]
    assert result["results"] == {"runner": "playwright", "report": False, "reason": "Playwright wrote no test report"}
    finding, = result_findings([result])
    assert finding["kind"] == "no_test_report"


@needs_node
def test_r10_a_failing_run_keeps_its_exit_code_and_names_its_failing_tests(stand_in):
    shutil.copy(FIXTURES / "mixed.xml", stand_in / "canned.xml")
    (stand_in / "exit.txt").write_text("1")
    result = run_check(Check("acceptance", RUN), stand_in)
    assert not result["passed"] and result["exit_code"] == 1
    assert result["results"]["failed_tests"] == [
        "T-1.1/streak.spec.ts > fails & <odd>", "T-1.1/streak.spec.ts > group › throws", "T-1.1/streak.spec.ts > too slow"]


@needs_node
def test_r10_a_run_that_exits_0_over_failed_tests_is_refused(stand_in):
    shutil.copy(FIXTURES / "mixed.xml", stand_in / "canned.xml")
    result = run_check(Check("acceptance", RUN), stand_in)
    assert result["passed"] and result["results"]["failed"] == 1 and result["results"]["errors"] == 2
    assert "failures_hidden" in [f["kind"] for f in result_findings([result])]


@needs_node
def test_r10_a_run_that_passes_but_writes_no_report_is_refused(stand_in):
    (stand_in / "canned.xml").unlink()
    result = run_check(Check("acceptance", RUN), stand_in)
    assert result["passed"] and result["results"]["report"] is False
    assert [f["kind"] for f in result_findings([result])] == ["no_test_report"]


@needs_node
def test_r10_with_an_app_the_report_is_asked_for_and_read_all_the_same(stand_in):
    import socket
    import sys

    from idea_to_scaffold.apps import Program
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    # not `python -m http.server`: its server looks the machine's name up as it binds, which can take a macOS
    # runner longer than the app is waited for
    (stand_in / "serve.py").write_text(
        "import http.server, socketserver, sys\n"
        "socketserver.ThreadingTCPServer.allow_reuse_address = True\n"
        "socketserver.ThreadingTCPServer(('127.0.0.1', int(sys.argv[1])), "
        "http.server.SimpleHTTPRequestHandler).serve_forever()\n")
    serve = f'"{sys.executable}" serve.py {port}'
    result = run_check(Check("acceptance", RUN), stand_in, app=[Program("web", serve, f"http://127.0.0.1:{port}/", "", 30)])
    assert result["passed"] and result["app"] == ["web"], result
    assert result["results"]["runner"] == "playwright" and result["results"]["tests"] == 1
    assert _argv(stand_in) == ["test", "--reporter=list,junit"]


# --- Playwright itself -------------------------------------------------------------------------------------------

MIXED = '''import { expect, test } from "@playwright/test";

test("passes", () => { expect(1).toBe(1); });
test("fails & <odd>", () => { expect(1, "the streak").toBe(2); });
test.skip("skipped", () => {});
test.describe("group", () => { test("throws", () => { throw new Error("boom"); }); });
test("too slow", async () => { test.setTimeout(300); await new Promise((r) => setTimeout(r, 5000)); });
'''
PASSING = 'import { expect, test } from "@playwright/test";\n\ntest("passes", () => { expect(1).toBe(1); });\n'
BROKEN = 'import { test } from "@playwright/test";\nimport "./nope";\n\ntest("never", () => {});\n'
KEYS = ("runner", "report", "tests", "passed", "failed", "errors", "skipped", "failed_tests", "failure_messages",
        "skipped_tests", "files")


@pytest.fixture
def runner(fullstack_plan, tmp_path) -> Path:  # noqa: F811
    """A full-stack scaffold with the end-to-end runner installed."""
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    assert run(root / "e2e", "pnpm", "install", "--ignore-workspace", "--frozen-lockfile").returncode == 0
    return root


def _real(root: Path, files: dict[str, str]) -> dict:
    from idea_to_scaffold.checks import read_report  # noqa: F401 - the fixtures are read with it
    with tempfile.TemporaryDirectory(prefix="its-held-out-") as folder:
        box = Path(folder)
        for rel, text in files.items():
            (box / rel).parent.mkdir(parents=True, exist_ok=True)
            (box / rel).write_text(text, encoding="utf-8")
        return run_check(Check("acceptance", E2E_ACCEPTANCE), root, black_box=box)


def _recorded(name: str) -> dict:
    from idea_to_scaffold.checks import read_report
    from idea_to_scaffold.stacks import PLAYWRIGHT
    return read_report(FIXTURES / name, PLAYWRIGHT)


@real_tools
def test_r10_real_a_mixed_run_reads_as_its_recorded_report_does(runner):
    result = _real(runner, {"T-1.1/streak.spec.ts": MIXED, "T-1.2/smoke.spec.ts": PASSING})
    assert not result["passed"] and result["exit_code"] == 1
    recorded = _recorded("mixed.xml")
    assert {k: result["results"][k] for k in KEYS} == {k: recorded[k] for k in KEYS}
    assert "Expected: 2" in result["output"]  # the list reporter still prints what a person reads
    assert heldout.failing_items({"results": {"failed_tests": [f"tests/acceptance/{t}" for t in
                                                               result["results"]["failed_tests"]]}},
                                 "tests/acceptance/") == ["T-1.1"]


@real_tools
def test_r10_real_a_passing_run_reads_as_its_recorded_report_does(runner):
    result = _real(runner, {"T-1.2/smoke.spec.ts": PASSING})
    assert result["passed"], result
    recorded = _recorded("passing.xml")
    assert {k: result["results"][k] for k in KEYS} == {k: recorded[k] for k in KEYS}
    assert result_findings([result]) == []


@real_tools
def test_r10_real_a_test_file_that_doesnt_load_fails_the_run_with_no_test_reported(runner):
    result = _real(runner, {"T-1.2/smoke.spec.ts": PASSING, "T-1.1/streak.spec.ts": BROKEN})
    assert not result["passed"] and result["results"]["report"] is True and result["results"]["tests"] == 0
    assert result["results"] == {**_recorded("load_error.xml")}
    assert "Cannot find module './nope'" in result["output"]


@real_tools
def test_r10_real_nothing_of_the_report_is_left_in_the_tree(runner):
    before = sorted(p.relative_to(runner).as_posix() for p in runner.rglob("*") if "node_modules" not in p.parts)
    _real(runner, {"T-1.2/smoke.spec.ts": PASSING})
    after = sorted(p.relative_to(runner).as_posix() for p in runner.rglob("*") if "node_modules" not in p.parts)
    assert after == before
