"""The scaffolded web app, really started by the gate's launcher for a Playwright test (R9). No browser here: the
test asks for the page as an HTTP client, so this needs pnpm and no Docker. `test_fullstack_end_to_end.py` lands an
item with the browser's container too."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from idea_to_scaffold import launcher, sandbox
from idea_to_scaffold.checks import Check, Settings, run_check
from idea_to_scaffold.gate import Policy
from idea_to_scaffold.package import E2E_ACCEPTANCE, E2E_SETUP, Package
from idea_to_scaffold.scaffold import scaffold

from .real import real_tools, run
from .test_fullstack_end_to_end import fullstack_plan  # noqa: F401 - fixture

SPEC = '''import { expect, test } from "@playwright/test";

test("the app serves its page", async ({ request }) => {
  const page = await request.get("/");
  expect(page.ok()).toBe(true);
  expect(await page.text()).toContain('EXPECTED');
});
'''


@pytest.fixture
def installed(fullstack_plan, tmp_path) -> Path:  # noqa: F811
    """A full-stack scaffold with the web app's and the runner's dependencies installed."""
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    assert run(root / "apps/web", "pnpm", "install", "--frozen-lockfile").returncode == 0
    assert E2E_SETUP == "cd e2e && pnpm install --ignore-workspace --frozen-lockfile"
    assert run(root / "e2e", "pnpm", "install", "--ignore-workspace", "--frozen-lockfile").returncode == 0
    return root


@pytest.fixture
def port():
    """The web app's port is this machine's when a check isn't sandboxed: one test at a time has it."""
    import fcntl
    with open(Path(tempfile.gettempdir()) / "its-test-port-5173.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield 5173


@pytest.fixture
def box():
    with tempfile.TemporaryDirectory(prefix="its-held-out-") as folder:
        yield Path(folder)


def _acceptance(root: Path, box: Path, expected: str, how: sandbox.Sandbox | None) -> dict:
    (box / "page.spec.ts").write_text(SPEC.replace("EXPECTED", expected), encoding="utf-8")
    policy = Policy.of(Package.load(root).manifest, "test")
    assert [program.name for program in policy.app] == ["web"]
    return run_check(Check("acceptance", E2E_ACCEPTANCE), root, Settings(timeout=300), black_box=box,
                     app=policy.app, sandbox=how)


@real_tools
def test_r9_real_the_gate_starts_the_scaffolded_web_app_and_a_playwright_test_gets_its_page(installed, box, port):
    result = _acceptance(installed, box, '<div id="root">', None)
    assert result["passed"] and result["app"] == ["web"], result
    assert launcher.answer("http://127.0.0.1:5173/", timeout=2) is not None  # Vite was stopped


@real_tools
def test_r9_real_a_page_that_isnt_what_the_test_expects_fails_the_check_and_shows_what_vite_printed(installed, box, port):
    result = _acceptance(installed, box, "no such text", None)
    assert not result["passed"] and "app_not_ready" not in result, result
    assert "[its] app: what web printed:" in result["output"] and "5173" in result["output"]


@real_tools
@pytest.mark.skipif(not sandbox.available(), reason="no user namespaces here (sandbox.available)")
def test_r9_real_sandboxed_vite_starts_without_the_network_and_the_test_reaches_it(installed, box):
    result = _acceptance(installed, box, '<div id="root">', sandbox.Sandbox("require", []))
    assert result["passed"] and result["sandbox"] == "on" and result["app"] == ["web"], result


@real_tools
def test_r9_real_a_web_app_that_wasnt_installed_never_gets_ready(fullstack_plan, tmp_path, box, port):  # noqa: F811
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    assert run(root / "e2e", "pnpm", "install", "--ignore-workspace", "--frozen-lockfile").returncode == 0
    result = _acceptance(root, box, '<div id="root">', None)
    assert result["app_not_ready"] and not result["passed"], result
    assert result["output"].startswith("[its] app: web ended before it was ready (exit code ")
