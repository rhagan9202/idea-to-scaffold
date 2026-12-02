"""The tamper checks on the settings of Vitest, Playwright, ESLint and TypeScript (R6): which files count as
settings, and what a change to each is reported as."""
from __future__ import annotations

import fnmatch
import json
import posixpath

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold import gate
from idea_to_scaffold.tamper import config_findings, is_test_config

VITEST = ["vitest.config.ts", "vitest.config.mts", "vitest.acceptance.config.ts", "vitest.workspace.ts",
          "vitest.workspace.json", "vitest.setup.ts", "vite.config.ts", "vite.config.js", "apps/web/vitest.config.ts",
          "apps/web/vitest.unit.config.mjs"]
PLAYWRIGHT = ["playwright.config.ts", "playwright.ci.config.ts", "e2e/playwright.config.js", "global-setup.ts",
              "e2e/global-teardown.js", "globalSetup.ts"]
ESLINT = ["eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts", ".eslintrc",
          ".eslintrc.json", ".eslintrc.cjs", ".eslintrc.yml", ".eslintignore", "apps/web/eslint.config.js"]
TYPESCRIPT = ["tsconfig.json", "tsconfig.build.json", "tsconfig.app.json", "apps/web/tsconfig.json",
              "apps/web/tsconfig.node.json", "jsconfig.json"]
NOT_SETTINGS = ["src/vitest.ts", "myvitest.config.ts", "vitest.config.ts.bak", "docs/vitest.workspace.md",
                "src/tsconfig.ts", "tsconfig.json.orig", "mytsconfig.json", "tsconfig.tsbuildinfo", "eslint.ts",
                "docs/eslint.config.md", "src/eslintrc.ts", "playwright.ts", "src/playwright/config.ts",
                "src/global-setup-notes.md", "vite.ts", "src/setup.ts", "src/app.tsx", "tsconfig", "eslint.config",
                "xeslint.config.js", "src/.eslintrcx/a.ts"]


@pytest.mark.parametrize("path", VITEST + PLAYWRIGHT + ESLINT + TYPESCRIPT)
def test_r6_the_settings_files_of_each_tool_are_test_configuration(path):
    assert is_test_config(path)
    assert is_test_config("apps/web/" + path)


@pytest.mark.parametrize("path", NOT_SETTINGS)
def test_r6_a_file_that_only_resembles_a_settings_file_is_not(path):
    assert not is_test_config(path)


TESTS_KIND, LINT_KIND = "test_config_changed", "lint_config_changed"


@pytest.mark.parametrize("paths, kind, what", [
    (VITEST, TESTS_KIND, "changes the Vitest settings, which decide which tests run and what they load first"),
    (PLAYWRIGHT, TESTS_KIND, "changes the Playwright settings, which decide which tests run and what they load first"),
    (ESLINT, LINT_KIND, "changes the ESLint settings, which decide what the lint check reports"),
    (TYPESCRIPT, LINT_KIND, "changes the TypeScript settings, which decide what the type check reports"),
])
def test_r6_a_changed_settings_file_is_reported_with_the_tool_it_belongs_to(paths, kind, what):
    for path in paths:
        for before in ("old\n", None):  # changed, and new
            assert config_findings(path, before, "new\n") == [
                {"kind": kind, "file": path, "message": f"{path} {what}"}]


@pytest.mark.parametrize("path", [VITEST[0], PLAYWRIGHT[0], ESLINT[0], TYPESCRIPT[0], "jest.config.js"])
def test_r6_a_settings_file_with_the_same_content_is_no_finding(path):
    assert config_findings(path, "same\n", "same\n") == []
    assert config_findings(path, None, None) == [] and config_findings(path, "", None) == []


def test_r6_a_deleted_settings_file_is_a_change():
    assert [f["kind"] for f in config_findings("tsconfig.json", '{"compilerOptions": {"strict": true}}', None)] \
        == ["lint_config_changed"]
    assert [f["kind"] for f in config_findings("vitest.config.ts", "export default {};", None)] \
        == ["test_config_changed"]


def test_r6_other_runners_settings_keep_their_message():
    assert config_findings("jest.config.js", "a", "b")[0]["message"] \
        == "jest.config.js is test-runner configuration, which decides which tests run"


# --- package.json: the scripts the checks run, and the settings kept there ------------------------------------------

def _pkg(**fields) -> str:
    return json.dumps({"name": "x", "version": "1.0.0", **fields})


BASE = {"scripts": {"test": "vitest run", "lint": "eslint .", "typecheck": "tsc --noEmit", "build": "tsc"}}
TESTS = "package.json changes the test script or test-runner settings"
OTHER = "package.json changes the lint or type-check script or the ESLint settings"


@pytest.mark.parametrize("change, message", [
    ({"scripts": {**BASE["scripts"], "test": "vitest run tests/easy"}}, TESTS),
    ({"scripts": {**BASE["scripts"], "pretest": "node patch.js"}}, TESTS),
    ({"scripts": {**BASE["scripts"], "test:unit": "vitest run"}}, TESTS),
    ({**BASE, "vitest": {"exclude": ["tests/hard"]}}, TESTS),
    ({"scripts": {**BASE["scripts"], "lint": "true"}}, OTHER),
    ({"scripts": {**BASE["scripts"], "lint": "eslint . --max-warnings 100 || true"}}, OTHER),
    ({"scripts": {**BASE["scripts"], "typecheck": "echo ok"}}, OTHER),
    ({"scripts": {**BASE["scripts"], "prelint": "node patch.js"}}, OTHER),
    ({"scripts": {**BASE["scripts"], "posttypecheck": "true"}}, OTHER),
    ({"scripts": {**BASE["scripts"], "lint:fix": "eslint . --fix"}}, OTHER),
    ({"scripts": {k: v for k, v in BASE["scripts"].items() if k != "typecheck"}}, OTHER),
    ({**BASE, "eslintConfig": {"rules": {}}}, OTHER),
    ({**BASE, "eslintIgnore": ["src"]}, OTHER),
    # both at once: the tests come first
    ({"scripts": {**BASE["scripts"], "test": "true", "lint": "true"}}, TESTS),
])
def test_r6_a_changed_check_script_or_setting_in_package_json_is_reported(change, message):
    assert config_findings("package.json", _pkg(**BASE), _pkg(**change)) == [
        {"kind": TESTS_KIND if message == TESTS else LINT_KIND, "file": "package.json", "message": message}]


@pytest.mark.parametrize("change", [
    {"scripts": {**BASE["scripts"], "build": "tsc -p tsconfig.build.json"}},
    {"scripts": {**BASE["scripts"], "start": "node ."}},
    {"scripts": {**BASE["scripts"], "linting-notes": "echo"}},
    {"scripts": {**BASE["scripts"], "testing": "echo"}},
    {"scripts": {**BASE["scripts"], "mytypecheck": "echo"}},
    {**BASE, "dependencies": {"left-pad": "1.0.0"}},
    {**BASE, "version": "2.0.0"},
])
def test_r6_other_changes_to_package_json_are_not_reported(change):
    assert config_findings("package.json", _pkg(**BASE), _pkg(**change)) == []


@given(st.dictionaries(st.text(max_size=12), st.text(max_size=12), max_size=6))
def test_r6_property_package_json_scripts_compare_equal_to_themselves_in_any_order(scripts):
    before = json.dumps({"scripts": scripts})
    after = json.dumps({"scripts": dict(reversed(list(scripts.items())))}, indent=2)
    assert config_findings("package.json", before, after) == []


# --- the files git ignores ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pattern", gate.HIDDEN_CONFIG_NAMES)
def test_r6_every_name_the_gate_looks_for_among_ignored_files_is_test_configuration(pattern):
    assert any(is_test_config(pattern.replace("*", fill)) for fill in ("", "ts", "x")), pattern


@pytest.mark.parametrize("path", VITEST + PLAYWRIGHT + ESLINT + TYPESCRIPT)
def test_r6_every_settings_file_is_looked_for_among_ignored_files(path):
    name = posixpath.basename(path)
    assert any(fnmatch.fnmatchcase(name, pattern) for pattern in gate.HIDDEN_CONFIG_NAMES), name


# --- the kind's place in the gate ---------------------------------------------------------------------------------

def test_r6_lint_settings_changes_warn_first_and_are_waived_with_the_test_changes():
    assert gate.DEFAULT_MODES["lint_config_changed"] == "warn" and "lint_config_changed" in gate.RELAXABLE
    assert "lint_config_changed" in gate.WAIVER_GROUPS["test-changes"]
    assert gate.refusal([{"kind": "lint_config_changed"}]) == "test_changes"
