"""A held-out end-to-end test can import the packages installed beside the runner (issue 67).

The held-out tests run from a folder outside the tree, and node looks for a package upward from the file that
imports it, so `import { AxeBuilder } from "@axe-core/playwright"` found nothing. The file `its` preloads into a
Playwright check now adds the runner's node_modules as the place to look last. First with node alone (the preload
on its own, then a check with a stand-in for Playwright), then with Playwright itself where ITS_REAL_TOOLS=1."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from idea_to_scaffold.checks import Check, run_check
from idea_to_scaffold.package import E2E_ACCEPTANCE
from idea_to_scaffold.stacks import PLAYWRIGHT_PRELOAD

from .real import real_tools
from .test_fullstack_end_to_end import fullstack_plan  # noqa: F401 - fixture
from .test_playwright_report import runner  # noqa: F401 - fixture

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node on PATH")
SPEC = 'console.log(JSON.stringify({ from: require("extra"), paths: process.env.NODE_PATH || "" }));\n'
FORKS = ('const { execFileSync } = require("node:child_process");\n'
         'process.stdout.write(execFileSync(process.execPath, [require("node:path").join(__dirname, "spec.js")]));\n')


def _package(folder: Path, says: str, name: str = "extra") -> None:
    (folder / name).mkdir(parents=True)
    (folder / name / "index.js").write_text(f"module.exports = {json.dumps(says)};\n", encoding="utf-8")


@pytest.fixture
def folders(tmp_path) -> tuple[Path, Path, Path]:
    """The runner's folder (its node_modules has `extra`), the held-out folder outside it, and the preload."""
    where = tmp_path / "my repo" / "e2e"  # a space in the path
    _package(where / "node_modules", "the runner's")
    box = tmp_path / "held out"
    box.mkdir()
    (box / "spec.js").write_text(SPEC, encoding="utf-8")
    (box / "forks.js").write_text(FORKS, encoding="utf-8")
    preload = tmp_path / "its-playwright.mjs"
    preload.write_text(PLAYWRIGHT_PRELOAD, encoding="utf-8", newline="\n")
    return where, box, preload


def _node(where: Path, box: Path, preload: Path, file: str = "spec.js", **env: str) -> subprocess.CompletedProcess:
    keep = {k: v for k, v in os.environ.items() if k not in ("NODE_PATH", "NODE_OPTIONS", "ITS_HELD_OUT")}
    return subprocess.run(["node", str(box / file)], cwd=where, capture_output=True, text=True, timeout=120,
                          env={**keep, "NODE_OPTIONS": f"--import {preload.as_uri()}", **env})


def _same(path: str, folder: Path) -> bool:
    """Whether `path` is `folder`, however node spelled it (a symlinked or shortened temp folder)."""
    return os.pathsep not in path and Path(path).samefile(folder)


@needs_node
def test_issue_67_a_held_out_test_finds_a_package_installed_beside_the_runner(folders):
    where, box, preload = folders
    done = _node(where, box, preload, ITS_HELD_OUT=str(box))
    assert done.returncode == 0, done.stderr
    said = json.loads(done.stdout)
    assert said["from"] == "the runner's" and _same(said["paths"], where / "node_modules")


@needs_node
def test_issue_67_without_a_held_out_folder_nothing_about_imports_changes(folders):
    where, box, preload = folders
    done = _node(where, box, preload)
    assert done.returncode != 0 and "Cannot find module 'extra'" in done.stderr
    (box / "spec.js").write_text('console.log(JSON.stringify(process.env.NODE_PATH || null));\n', encoding="utf-8")
    assert json.loads(_node(where, box, preload).stdout) is None


@needs_node
def test_issue_67_a_package_beside_the_tests_wins_over_the_runners(folders):
    where, box, preload = folders
    _package(box / "node_modules", "the tests' own")
    assert json.loads(_node(where, box, preload, ITS_HELD_OUT=str(box)).stdout)["from"] == "the tests' own"


@needs_node
def test_issue_67_a_node_path_already_set_is_kept_and_looked_in_first(folders, tmp_path):
    where, box, preload = folders
    _package(tmp_path / "other", "another folder's")
    _package(where / "node_modules", "only the runner's", name="second")
    (box / "spec.js").write_text('console.log(JSON.stringify([require("extra"), require("second"), '
                                 'process.env.NODE_PATH]));\n', encoding="utf-8")
    done = _node(where, box, preload, ITS_HELD_OUT=str(box), NODE_PATH=str(tmp_path / "other"))
    assert done.returncode == 0, done.stderr
    first, second, paths = json.loads(done.stdout)
    assert (first, second) == ("another folder's", "only the runner's")
    kept, added = paths.split(os.pathsep)
    assert kept == str(tmp_path / "other") and _same(added, where / "node_modules")


@needs_node
def test_issue_67_a_process_the_runner_starts_finds_the_package_too_and_adds_the_folder_once(folders):
    where, box, preload = folders  # Playwright loads a test file again in each worker, a process of its own
    done = _node(where, box, preload, "forks.js", ITS_HELD_OUT=str(box))
    assert done.returncode == 0, done.stderr
    said = json.loads(done.stdout)
    assert said["from"] == "the runner's" and _same(said["paths"], where / "node_modules")  # one folder, not two


# --- a check ---------------------------------------------------------------------------------------------------------

# Stands in for node_modules/@playwright/test/cli.js: loads every test in the held-out folder, as Playwright does
LOADS = """const { readdirSync } = require("node:fs");
const { join } = require("node:path");
for (const name of readdirSync(process.env.ITS_HELD_OUT)) {
  if (name.endsWith(".spec.js")) require(join(process.env.ITS_HELD_OUT, name));
}
"""
RUN = "cd e2e && node node_modules/@playwright/test/cli.js test"


@pytest.fixture
def project(tmp_path) -> tuple[Path, Path]:
    """A tree whose e2e folder holds the stand-in and one more package, and a held-out folder with one test."""
    root = tmp_path / "my repo"
    modules = root / "e2e" / "node_modules"
    (modules / "@playwright" / "test").mkdir(parents=True)
    (modules / "@playwright" / "test" / "cli.js").write_text(LOADS, encoding="utf-8")
    _package(modules / "@axe-core", "axe", name="playwright")
    box = tmp_path / "held out"
    box.mkdir()
    (box / "a11y.spec.js").write_text('const axe = require("@axe-core/playwright");\n'
                                      'require("node:fs").writeFileSync("loaded.txt", axe);\n', encoding="utf-8")
    return root, box


@needs_node
def test_issue_67_a_black_box_playwright_check_runs_a_test_that_imports_a_second_package(project):
    root, box = project
    result = run_check(Check("acceptance", RUN), root, black_box=box)
    assert result["passed"] and result["exit_code"] == 0, result
    assert (root / "e2e" / "loaded.txt").read_text() == "axe"  # the test ran, in the runner's folder


@needs_node
def test_issue_67_a_package_the_runner_doesnt_have_is_still_a_failed_check(project):
    root, box = project
    (box / "b.spec.js").write_text('require("@not/installed");\n', encoding="utf-8")
    result = run_check(Check("acceptance", RUN), root, black_box=box)
    assert not result["passed"] and result["exit_code"] != 0
    assert "Cannot find module '@not/installed'" in result["output"]


# --- Playwright itself -----------------------------------------------------------------------------------------------

AXE_LIKE = ('import { expect, test } from "@playwright/test";\nimport { probe } from "its-probe";\n\n'
            'test("imports a second package", () => { expect(probe).toBe("found"); });\n')


@real_tools
def test_issue_67_real_a_held_out_spec_imports_a_package_installed_beside_playwright(runner, tmp_path):  # noqa: F811
    probe = runner / "e2e" / "node_modules" / "its-probe"
    probe.mkdir()
    (probe / "index.js").write_text('exports.probe = "found";\n', encoding="utf-8")
    box = tmp_path / "its-held-out"
    (box / "T-1.1").mkdir(parents=True)
    (box / "T-1.1" / "probe.spec.ts").write_text(AXE_LIKE, encoding="utf-8")
    result = run_check(Check("acceptance", E2E_ACCEPTANCE), runner, black_box=box)
    assert result["passed"], result
    assert result["results"]["tests"] == 1 and result["results"]["passed"] == 1
