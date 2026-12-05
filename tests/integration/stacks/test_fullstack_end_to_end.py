"""A plan made the way `its new --stack fullstack` makes it, from scaffold to a landed item (R2): the Streak plan
with the stack, commands and components of a fresh full-stack plan, then one item changed in both components and
taken through `its start`, `its done` and `its land` with the real tools."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from idea_to_scaffold import blocks
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import E2E_SETUP, Package, fullstack_backlog, new_package
from idea_to_scaffold.scaffold import scaffold

from ...test_landing import git_identity  # noqa: F401 - fixture
from ...test_parallel import git, run_json, set_field
from .real import real_tools
from .real import run as _run

CI = ".github/workflows/ci.yml"
COMMAND_LIST = re.compile(r"(?m)^- \*\*Setup:\*\* .*\n(?:- \*\*(?:Test|Lint|Run):\*\* .*\n)+")


def _sections(text: str) -> dict[str, str]:
    """A manifest's top-level sections by key, each with the comment lines above it."""
    found: dict[str, str] = {}
    held: list[str] = []
    key = ""
    for line in text.splitlines(keepends=True):
        if re.match(r"[A-Za-z_]+:", line):
            key = line.split(":")[0]
            found[key] = "".join(held) + line
            held = []
        elif line.startswith("#") or not line.strip():
            held.append(line)
        else:
            found[key] += "".join(held) + line
            held = []
    return found


@pytest.fixture
def fullstack_plan(plan: Path, tmp_path: Path) -> Path:
    """The Streak plan as a full-stack one: what `its new --stack fullstack` writes, in place of its python stack."""
    new_package(tmp_path / "blank", "lite", "fullstack")
    fresh = _sections((tmp_path / "blank/package.yaml").read_text(encoding="utf-8"))
    mine = _sections((plan / "package.yaml").read_text(encoding="utf-8"))
    mine.update({key: fresh[key] for key in ("stack", "commands", "components")})
    (plan / "package.yaml").write_text("".join(mine.values()), encoding="utf-8")
    backlog = plan / "planning/07-backlog.md"
    backlog.write_text(fullstack_backlog(backlog.read_text(encoding="utf-8")), encoding="utf-8")
    agents = plan / "AGENTS.md"  # Streak's hand-written python commands: the generated block takes their place
    text, count = COMMAND_LIST.subn(f"{blocks.MD_START}\n{blocks.MD_END}\n", agents.read_text(encoding="utf-8"))
    assert count == 1
    agents.write_text(text, encoding="utf-8")
    assert main(["link", str(plan)]) == 0
    return plan


def test_r2_the_sections_helper_keeps_every_line(tmp_path):
    new_package(tmp_path / "blank", "lite", "fullstack")
    text = (tmp_path / "blank/package.yaml").read_text(encoding="utf-8")
    parts = _sections(text)
    assert "".join(parts.values()) == text and list(parts)[:3] == ["spec_version", "profile", "project"]


def test_r2_a_fullstack_plan_is_valid_and_ready_to_scaffold(fullstack_plan, capsys):
    code, report = run_json(capsys, "validate", str(fullstack_plan))
    assert code == 0 and report["errors"] == [], report["errors"]
    said = [w for w in report["warnings"] if "component" in w.lower() or "AGENTS.md" in w or "HANDOFF.md" in w]
    assert said == [], said


def test_r2_a_fullstack_scaffold_has_both_components_and_nothing_of_one_stack_at_the_root(fullstack_plan, tmp_path):
    result = scaffold(fullstack_plan, tmp_path / "out", git=False)
    root = result.path
    for rel in ("apps/web/package.json", "apps/web/pnpm-lock.yaml", "apps/api/pyproject.toml", "apps/api/uv.lock",
                "pnpm-workspace.yaml", CI):
        assert (root / rel).is_file(), rel
    for rel in ("package.json", "pyproject.toml", "uv.lock", "pnpm-lock.yaml", "src", "tests"):
        assert not (root / rel).exists(), rel
    assert not [w for w in result.warnings if "skeleton" in w or "uv.lock" in w], result.warnings


def test_r2_a_fullstack_scaffolds_ci_runs_the_components_commands_after_the_runners_setup(fullstack_plan, tmp_path,
                                                                                         capsys):
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    steps = [s for s in yaml.safe_load((root / CI).read_text())["jobs"]["test"]["steps"]
             if "run" in s and s["run"] != "corepack enable"]
    assert steps[0] == {"run": E2E_SETUP}  # R8: the end-to-end runner, from the root; CI never runs the tests
    assert not [s for s in steps if "playwright" in s["run"]]
    assert [(s["name"], s["run"], s["working-directory"]) for s in steps[1:]] == [
        ("web: setup", "pnpm install --frozen-lockfile", "apps/web"),
        ("web: lint", "pnpm typecheck && pnpm lint", "apps/web"),
        ("web: test", "pnpm test", "apps/web"),
        ("api: setup", "uv sync", "apps/api"),
        ("api: lint", "uv run ruff check .", "apps/api"),
        ("api: test", "uv run pytest", "apps/api"),
    ]
    code, out = run_json(capsys, "link", "--check", str(root))
    assert code == 0 and out["changed"] == []


def test_r2_a_fullstack_scaffold_tells_agents_only_commands_that_run_something(fullstack_plan, tmp_path):
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    lines = blocks.command_lines(Package.load(root))
    assert lines[0] == f"- **Setup:** `{E2E_SETUP}`"
    assert lines[1] == "- **web** (`apps/web`, typescript, react), from that folder:"
    assert not [line for line in lines if "`true`" in line or "``" in line]
    for rel in ("AGENTS.md", "HANDOFF.md"):
        assert "\n".join([blocks.MD_START, *lines, blocks.MD_END]) in (root / rel).read_text(), rel


def test_r2_a_package_without_components_still_lists_a_command_that_is_true(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    manifest = root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace('lint: "uv run ruff check ."', 'lint: "true"'))
    assert "- **Lint:** `true`" in blocks.command_lines(Package.load(root))


# --- with the real tools: one item, from a fresh scaffold to main ------------------------------------------------

API_CODE = '''def current(days: list[bool]) -> int:
    """How many of the latest days in a row were kept."""
    count = 0
    for kept in reversed(days):
        if not kept:
            break
        count += 1
    return count
'''
API_TEST = '''import os
import socket

from streak_api.streak import current


def test_r12_the_database_the_scaffolds_gate_started_answers():
    port = int(os.environ["DB_PORT"])
    with socket.create_connection((os.environ["DB_HOST"], port), timeout=10) as db:
        assert db.getpeername()[1] == port


def test_fr_001_the_streak_counts_the_latest_run():
    assert current([True, False, True, True]) == 2
    assert current([]) == 0 and current([True, False]) == 0
'''
WEB_CODE = '''export function Streak({ days }: { days: number }) {
  return <p>{days === 1 ? "1 day" : `${days} days`}</p>;
}
'''
WEB_TEST = '''import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { Streak } from "../src/Streak";

test("the streak says how many days", () => {
  render(<Streak days={3} />);
  expect(screen.getByText("3 days")).toBeInTheDocument();
});

test("one day is singular", () => {
  render(<Streak days={1} />);
  expect(screen.getByText("1 day")).toBeInTheDocument();
});
'''
WORK = {"apps/api/src/streak_api/streak.py": API_CODE, "apps/api/tests/test_streak.py": API_TEST,
        "apps/web/src/Streak.tsx": WEB_CODE, "apps/web/tests/Streak.test.tsx": WEB_TEST}
CHECKS = ["web:test", "web:lint", "api:test", "api:lint"]


def _work(wt: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (wt / rel).write_text(text, encoding="utf-8")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "the streak, in both [T-1.1]")


@pytest.fixture
def started(fullstack_plan, tmp_path, capsys, git_identity) -> tuple[Path, Path, dict]:  # noqa: F811
    """A fresh full-stack scaffold with T-1.1 claimed in a new worktree: (the repository, the worktree, start's report)."""
    root = scaffold(fullstack_plan, tmp_path / "out", git=True).path
    set_field(root, "T-1.1", "Touches", "`apps/**`")
    code, out = run_json(capsys, "start", "T-1.1", str(root), "--worktree")
    assert code == 0, out
    return root, Path(out["claim"]["worktree"]), out


@real_tools
def test_r2_real_start_installs_both_components_from_their_shipped_lockfiles(started):
    root, wt, out = started
    setup = out["setup"]
    assert setup["passed"], setup
    assert [step["name"] for step in setup["steps"]] == ["setup", "web:setup", "api:setup"]
    assert (wt / "apps/web/node_modules").is_dir() and (wt / "apps/api/.venv").is_dir()
    assert (wt / "e2e/node_modules/@playwright/test").is_dir()  # R8: the end-to-end runner, from its own lockfile
    assert setup["lockfiles"] == []  # the lockfiles were committed by the scaffold, and setup left them alone
    assert git(wt, "status", "--porcelain") == ""


@real_tools
def test_r2_real_an_item_that_changes_both_components_lands_through_the_gate(started, capsys):
    root, wt, _ = started
    _work(wt, WORK)
    code, done = run_json(capsys, "done", "T-1.1", str(wt))
    assert code == 0 and done["ok"], done
    assert [c["name"] for c in done["checks"]] == CHECKS and all(c["passed"] for c in done["checks"])
    assert not [f for f in done["findings"] if f["mode"] != "warn"], done["findings"]
    git(wt, "commit", "-qam", "done [T-1.1]")
    code, landed = run_json(capsys, "land", "T-1.1", "--dir", str(root))
    assert code == 0, landed
    for rel in WORK:
        assert (root / rel).is_file(), rel
    assert "Land T-1.1" in git(root, "log", "-1", "--format=%s")
    assert git(root, "status", "--porcelain") == ""


@real_tools
def test_r2_real_a_broken_component_stops_the_item_and_names_the_check(started, capsys):
    root, wt, _ = started
    _work(wt, {**WORK, "apps/api/src/streak_api/streak.py": API_CODE.replace("count += 1", "count += 2")})
    code, out = run_json(capsys, "done", "T-1.1", str(wt))
    assert code == 5, out
    failed = [c["name"] for c in out["error"]["checks"] if not c["passed"]]
    assert failed == ["api:test"], out["error"]["checks"]


@real_tools
def test_r2_real_a_type_error_in_the_web_component_stops_the_item(started, capsys):
    root, wt, _ = started
    _work(wt, {**WORK, "apps/web/src/Streak.tsx": WEB_CODE.replace("days: number }", "days: string }")})
    code, out = run_json(capsys, "done", "T-1.1", str(wt))
    assert code == 5, out
    assert "web:lint" in [c["name"] for c in out["error"]["checks"] if not c["passed"]]


@real_tools
def test_r2_real_the_scaffolds_own_ci_commands_pass_in_a_fresh_clone(fullstack_plan, tmp_path):
    root = scaffold(fullstack_plan, tmp_path / "out", git=True).path
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(root), str(clone))
    steps = yaml.safe_load((clone / CI).read_text())["jobs"]["test"]["steps"]
    ran = [s for s in steps if "working-directory" in s]
    assert len(ran) == 6
    for step in ran:
        done = _run(clone / step["working-directory"], "sh", "-c", step["run"])
        assert done.returncode == 0, (step["name"], done.stdout + done.stderr)
    assert git(clone, "status", "--porcelain") == ""
    assert main(["validate", str(clone)]) == 0


# --- the held-out end-to-end tests, with real Playwright (R8) -----------------------------------------------------

SPEC = '''import { existsSync } from "node:fs";
import { join, resolve } from "node:path";

import { expect, test } from "@playwright/test";

test("the streak is in the tree, and this test is not", () => {
  const tree = resolve(process.env.ITS_TREE!);
  expect(existsSync(join(tree, "apps/web/src/Streak.tsx"))).toBe(EXPECTED);
  expect(resolve(__dirname).startsWith(tree)).toBe(false);
  expect(resolve(__dirname).startsWith(resolve(process.env.ITS_HELD_OUT!))).toBe(true);
});
'''


def _held_out(root: Path, capsys, spec: str) -> None:
    """Store `spec` as T-1.1's held-out end-to-end test, as the lead does on the integration branch."""
    file = root / "tests/acceptance/T-1.1/streak.spec.ts"
    file.parent.mkdir(parents=True)
    file.write_text(spec, encoding="utf-8")
    code, out = run_json(capsys, "heldout", "add", "T-1.1", "--dir", str(root))
    assert code == 0 and out["stored"] == ["T-1.1/streak.spec.ts"], out
    assert not file.exists() and git(root, "status", "--porcelain") == ""  # in the store, and nowhere in the tree


@real_tools
def test_r8_real_a_held_out_playwright_test_runs_from_outside_the_tree_when_the_item_lands(started, capsys):
    root, wt, _ = started
    _held_out(root, capsys, SPEC.replace("EXPECTED", "true"))
    assert not (wt / "tests/acceptance").exists()  # hidden from the agent's worktree
    _work(wt, WORK)
    code, done = run_json(capsys, "done", "T-1.1", str(wt))
    assert code == 0 and [c["name"] for c in done["checks"]] == CHECKS, done  # the agent's own run has no such check
    git(wt, "commit", "-qam", "done [T-1.1]")
    code, out = run_json(capsys, "land", "T-1.1", "--dir", str(root))
    assert code == 0, out
    landed = out["landed"][0]
    held = landed["held_out"]
    assert held["black_box"] and held["included"] == ["T-1.1"] and held["store"] == ["T-1.1"], held
    acceptance = next(c for c in landed["checks"] if c["name"] == "acceptance")
    assert acceptance["passed"] and acceptance["command"] == "cd e2e && pnpm exec playwright test", acceptance
    assert acceptance["sandbox"] in ("on", "unavailable")
    assert not list((root / "tests").rglob("*.spec.ts")) and not (root / "e2e/tests").exists()
    assert git(root, "status", "--porcelain") == ""


@real_tools
def test_r8_real_a_failing_held_out_playwright_test_keeps_the_item_from_landing(started, capsys):
    root, wt, _ = started
    _held_out(root, capsys, SPEC.replace("EXPECTED", "false"))
    _work(wt, WORK)
    assert run_json(capsys, "done", "T-1.1", str(wt))[0] == 0
    git(wt, "commit", "-qam", "done [T-1.1]")
    before = git(root, "rev-parse", "main")
    code, out = run_json(capsys, "land", "T-1.1", "--dir", str(root))
    assert code == 7 and not out["landed"], out
    failed = [c["name"] for c in out["skipped"][0]["checks"] if not c["passed"]]
    assert failed == ["acceptance"], out
    assert git(root, "rev-parse", "main") == before


# --- the page, in the browser's container (R9) -----------------------------------------------------------------------

PAGE_SPEC = '''import { expect, test } from "@playwright/test";

test("the page says it works", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "HEADING" })).toBeVisible({ timeout: 30000 });
});
'''


@real_tools
def test_r9_real_the_gate_starts_the_web_app_and_the_browsers_container_opens_its_page(started, capsys):
    root, wt, _ = started
    _held_out(root, capsys, PAGE_SPEC.replace("HEADING", "It works"))
    _work(wt, WORK)
    assert run_json(capsys, "done", "T-1.1", str(wt))[0] == 0
    git(wt, "commit", "-qam", "done [T-1.1]")
    code, out = run_json(capsys, "land", "T-1.1", "--dir", str(root))
    assert code == 0, out
    acceptance = next(c for c in out["landed"][0]["checks"] if c["name"] == "acceptance")
    assert acceptance["passed"] and acceptance["app"] == ["web"], acceptance
    assert acceptance["sandbox"] in ("on", "unavailable")
    assert git(root, "status", "--porcelain") == ""


@real_tools
def test_r9_real_a_page_without_what_the_held_out_test_looks_for_keeps_the_item_from_landing(started, capsys):
    root, wt, _ = started
    _held_out(root, capsys, PAGE_SPEC.replace("HEADING", "Your streak"))
    _work(wt, WORK)
    assert run_json(capsys, "done", "T-1.1", str(wt))[0] == 0
    git(wt, "commit", "-qam", "done [T-1.1]")
    code, out = run_json(capsys, "land", "T-1.1", "--dir", str(root))
    assert code == 7 and not out["landed"], out
    failed = next(c for c in out["skipped"][0]["checks"] if c["name"] == "acceptance")
    assert not failed["passed"] and failed["app"] == ["web"] and "app_not_ready" not in failed, failed


# --- the report (R10) ------------------------------------------------------------------------------------------------

@real_tools
def test_r10_real_a_failing_end_to_end_test_is_named_to_the_lead_with_the_item_it_belongs_to(started, capsys):
    root, wt, _ = started
    _held_out(root, capsys, PAGE_SPEC.replace("HEADING", "Your streak"))
    _work(wt, WORK)
    assert run_json(capsys, "done", "T-1.1", str(wt))[0] == 0
    git(wt, "commit", "-qam", "done [T-1.1]")
    code, out = run_json(capsys, "land", "T-1.1", "--dir", str(root))
    assert code == 7, out
    skipped = out["skipped"][0]
    assert skipped["held_out_failed"] == ["T-1.1"], skipped
    failed = next(c for c in skipped["checks"] if c["name"] == "acceptance")
    results = failed["results"]
    assert (results["runner"], results["report"], results["tests"], results["passed"]) == ("playwright", True, 1, 0)
    assert results["failed_tests"] == ["tests/acceptance/T-1.1/streak.spec.ts > the page says it works"]
    assert "Your streak" in failed["output"]  # the lead sees what the test looked for


@real_tools
def test_r10_real_a_passing_end_to_end_run_is_counted(started, capsys):
    root, wt, _ = started
    _held_out(root, capsys, PAGE_SPEC.replace("HEADING", "It works"))
    _work(wt, WORK)
    assert run_json(capsys, "done", "T-1.1", str(wt))[0] == 0
    git(wt, "commit", "-qam", "done [T-1.1]")
    code, out = run_json(capsys, "land", "T-1.1", "--dir", str(root))
    assert code == 0, out
    results = next(c for c in out["landed"][0]["checks"] if c["name"] == "acceptance")["results"]
    assert (results["runner"], results["tests"], results["passed"], results["failed"]) == ("playwright", 1, 1, 0)
