"""The end-to-end tests' runner a full-stack scaffold gets in `e2e/` (R8): Playwright, held to the version of the
browser image, with a config that takes its tests from the folder the gate names."""
from __future__ import annotations

import json
import re

import yaml

from idea_to_scaffold.containers import PLAYWRIGHT
from idea_to_scaffold.package import E2E_ACCEPTANCE, E2E_SETUP, templates_dir

RUNNER = templates_dir() / "workspace/e2e"
CONFIG = (RUNNER / "playwright.config.ts").read_text(encoding="utf-8")


def test_r8_the_runner_is_three_files():
    assert sorted(p.name for p in RUNNER.iterdir()) == ["package.json", "playwright.config.ts", "pnpm-lock.yaml"]


def test_r8_the_runners_playwright_is_the_browser_images_version():
    package = json.loads((RUNNER / "package.json").read_text(encoding="utf-8"))
    assert package["devDependencies"] == {"@playwright/test": PLAYWRIGHT} and package["private"] is True
    assert "dependencies" not in package and "scripts" not in package
    browser = json.loads((templates_dir() / "workspace/containers/browser/package.json").read_text(encoding="utf-8"))
    assert browser["dependencies"] == package["devDependencies"]  # a client of another release is refused


def test_r8_the_runners_lockfile_holds_that_version_and_nothing_else():
    lock = yaml.safe_load((RUNNER / "pnpm-lock.yaml").read_text(encoding="utf-8"))
    assert lock["importers"]["."]["devDependencies"] == {
        "@playwright/test": {"specifier": PLAYWRIGHT, "version": PLAYWRIGHT}}
    assert set(lock["packages"]) == {f"@playwright/test@{PLAYWRIGHT}", f"playwright@{PLAYWRIGHT}",
                                     f"playwright-core@{PLAYWRIGHT}"}
    for name, entry in lock["packages"].items():
        assert entry["resolution"]["integrity"].startswith("sha512-"), name


def test_r8_the_runner_uses_the_pnpm_the_typescript_skeletons_use():
    package = json.loads((RUNNER / "package.json").read_text(encoding="utf-8"))
    react = (templates_dir() / "stacks/react/package.json.tmpl").read_text(encoding="utf-8")
    assert f'"packageManager": "{package["packageManager"]}"' in react


def test_r8_the_config_takes_its_tests_from_the_folder_the_gate_names():
    assert "const { BROWSER_HOST, BROWSER_PORT, ITS_HELD_OUT } = process.env;" in CONFIG
    assert '  testDir: ITS_HELD_OUT || "./tests",\n' in CONFIG


def test_r8_the_config_keeps_what_a_failure_writes_out_of_the_tree():
    assert '  outputDir: join(tmpdir(), "its-e2e-results"),\n' in CONFIG
    assert 'import { tmpdir } from "node:os";' in CONFIG and 'import { join } from "node:path";' in CONFIG


def test_r8_the_config_refuses_a_test_marked_only_and_drives_the_gates_browser_when_there_is_one():
    assert "  forbidOnly: true,\n" in CONFIG
    assert ('    ...(BROWSER_HOST && BROWSER_PORT\n      ? { connectOptions: { wsEndpoint: "ws://" + BROWSER_HOST + ":" + '
            'BROWSER_PORT + "/", exposeNetwork: "<loopback>" } }\n      : {}),\n') in CONFIG


def test_r9_the_config_opens_pages_at_the_address_the_gate_starts_the_web_app_at():
    from idea_to_scaffold.scaffold import WEB_PORT
    assert f'    baseURL: "http://127.0.0.1:{WEB_PORT}",\n' in CONFIG
    # the browser is in a container: its requests to this machine come back through the tests' connection
    assert CONFIG.count('exposeNetwork: "<loopback>"') == 1


def test_r8_the_config_has_nothing_the_scaffold_would_fill_in():
    assert "${" not in CONFIG  # the scaffold substitutes ${name} in every file it writes
    assert not re.search(r"\$[A-Za-z_]", CONFIG)


def test_r8_the_commands_install_the_runner_from_its_lockfile_and_run_it_from_its_folder():
    assert E2E_SETUP == "cd e2e && pnpm install --ignore-workspace --frozen-lockfile"
    assert E2E_ACCEPTANCE == "cd e2e && pnpm exec playwright test"
