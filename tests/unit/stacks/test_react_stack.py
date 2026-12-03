"""The react skeleton: TypeScript with React, whose component tests run in jsdom (R7)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from string import Template

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.package import COMMAND_NOTES, STACK_FIELDS, STACKS
from idea_to_scaffold.stacks import TYPESCRIPT_SCRIPTS, skeleton, skeleton_scripts, stack_commands, stack_name
from idea_to_scaffold.tamper import compare, config_findings, is_test_config

SKELETON = Path(__file__).resolve().parents[3] / "src/idea_to_scaffold/templates/stacks/react"
VARIABLES = {"slug": "demo", "summary": "A demo.", "runtime": "22", "acceptance": "tests/acceptance"}
BROWSERS = re.compile(r"^/?'?(playwright|playwright-core|puppeteer|puppeteer-core|webdriverio|selenium-webdriver"
                      r"|@playwright/|@vitest/browser|chromium|happy-dom)")


def _text(name: str) -> str:
    return Template((SKELETON / name).read_text(encoding="utf-8")).substitute(VARIABLES)


def _package_json() -> dict:
    return json.loads(_text("package.json.tmpl"))


# --- which skeleton a stack gets -----------------------------------------------------------------------------------

@pytest.mark.parametrize("language, framework", [
    ("typescript", "react"), ("ts", "react"), ("TypeScript", " React "), ("typescript", "REACT"), ("react", ""),
    ("react", None), ("React", "react"),
])
def test_r7_typescript_with_the_react_framework_gets_the_react_skeleton(language, framework):
    assert skeleton(language, framework) == "react"


@pytest.mark.parametrize("language, framework, name", [
    ("typescript", "", "typescript"), ("typescript", None, "typescript"), ("ts", "vue", "typescript"),
    ("typescript", "preact", "typescript"), ("typescript", "react-native", "typescript"),
    ("python", "react", "python"), ("node", "react", "node"), ("javascript", "react", "node"),
    ("python", "fastapi", "python"), ("", "react", ""), (None, None, ""), ("go", "", "go"),
])
def test_r7_any_other_stack_keeps_its_own_skeleton(language, framework, name):
    assert skeleton(language, framework) == name


@given(st.text(max_size=12), st.one_of(st.none(), st.text(max_size=12)))
def test_r7_property_the_skeleton_is_react_or_the_languages_own(language, framework):
    assert skeleton(language, framework) in ("react", stack_name(language))


def test_r7_the_stack_can_be_asked_for_and_fills_in_its_manifest_fields():
    assert STACKS[:4] == ("python", "node", "typescript", "react")
    assert STACK_FIELDS["react"] == {**STACK_FIELDS["typescript"], "framework": "react"}
    assert STACK_FIELDS["react"]["language"] == "typescript"
    assert {name for stack, name in COMMAND_NOTES if stack == "react"} == {"test", "lint", "acceptance"}


def test_r7_the_stacks_commands_are_the_typescript_stacks():
    assert stack_commands("react") == stack_commands("typescript")
    assert stack_commands("react")["test"] == "pnpm test"


# --- the skeleton's files agree with each other ----------------------------------------------------------------

def test_r7_the_skeletons_scripts_have_the_ones_the_stacks_commands_run():
    scripts = _package_json()["scripts"]
    assert {name: scripts[name] for name in TYPESCRIPT_SCRIPTS} == TYPESCRIPT_SCRIPTS == skeleton_scripts("react")
    assert set(scripts) - set(TYPESCRIPT_SCRIPTS) == {"dev", "build", "preview"}
    assert (scripts["dev"], scripts["build"], scripts["preview"]) == ("vite", "vite build", "vite preview")


def test_r7_the_scripts_handed_out_are_a_copy():
    skeleton_scripts("react")["test"] = "true"
    assert skeleton_scripts("react")["test"] == "vitest run"


def test_r7_the_package_json_has_react_and_the_tools_to_test_components_without_a_browser():
    data = _package_json()
    assert (data["name"], data["description"], data["private"], data["type"]) == ("demo", "A demo.", True, "module")
    assert data["engines"] == {"node": ">=22"} and data["packageManager"].startswith("pnpm@")
    assert set(data["dependencies"]) == {"react", "react-dom"}
    assert set(data["devDependencies"]) == {
        "@eslint/js", "@testing-library/dom", "@testing-library/jest-dom", "@testing-library/react",
        "@testing-library/user-event", "@types/node", "@types/react", "@types/react-dom", "@vitejs/plugin-react",
        "eslint", "eslint-plugin-react-hooks", "jsdom", "typescript", "typescript-eslint", "vite", "vitest"}
    assert not [name for name in {**data["dependencies"], **data["devDependencies"]} if BROWSERS.search(name)]


def test_r7_the_react_skeleton_pins_the_shared_tools_as_the_typescript_skeleton_does():
    other = json.loads(Template((SKELETON.parent / "typescript/package.json.tmpl").read_text(encoding="utf-8"))
                       .substitute(VARIABLES))
    mine = _package_json()
    assert mine["packageManager"] == other["packageManager"]
    assert {name: mine["devDependencies"][name] for name in other["devDependencies"]} == other["devDependencies"]


def test_r7_the_shipped_lockfile_locks_exactly_what_package_json_asks_for():
    """`pnpm install --frozen-lockfile` refuses a lockfile whose specifiers differ from package.json's."""
    lock = yaml.safe_load((SKELETON / "pnpm-lock.yaml").read_text(encoding="utf-8"))
    locked, data = lock["importers"]["."], _package_json()
    for group in ("dependencies", "devDependencies"):
        assert {name: entry["specifier"] for name, entry in locked[group].items()} == data[group]
        assert all(entry["version"] for entry in locked[group].values())


def test_r7_nothing_the_lockfile_installs_is_a_browser_or_drives_one():
    lock = yaml.safe_load((SKELETON / "pnpm-lock.yaml").read_text(encoding="utf-8"))
    assert len(lock["packages"]) > 50 and any(name.startswith("jsdom@") for name in lock["packages"])
    assert not [name for name in lock["packages"] if BROWSERS.search(name)]


@pytest.mark.parametrize("name, held", [("vitest.config.ts.tmpl", False), ("vitest.acceptance.config.ts.tmpl", True)])
def test_r7_both_test_configs_render_components_into_jsdom_with_the_setup_file(name, held):
    text = _text(name)
    assert 'environment: "jsdom",' in text and 'setupFiles: ["vitest.setup.ts"],' in text
    assert "plugins: [react()]," in text and "browser" not in text.replace("no browser", "")
    if held:
        assert 'include: ["tests/acceptance/**/*.test.{ts,tsx}"]' in text and "exclude" not in text
    else:
        assert 'include: ["tests/**/*.test.{ts,tsx}"]' in text and '"tests/acceptance/**"],' in text


def test_r7_the_setup_file_adds_the_dom_matchers_and_cleans_up_after_each_test():
    text = (SKELETON / "vitest.setup.ts").read_text(encoding="utf-8")
    assert 'import "@testing-library/jest-dom/vitest";' in text
    assert re.search(r"afterEach\(\(\) => \{\n  cleanup\(\);\n\}\);", text)


def test_r7_the_compiler_is_strict_reads_jsx_and_only_checks():
    options = json.loads((SKELETON / "tsconfig.json").read_text(encoding="utf-8"))["compilerOptions"]
    assert options["strict"] is True and options["noEmit"] is True and options["noUncheckedIndexedAccess"] is True
    assert options["jsx"] == "react-jsx" and "DOM" in options["lib"]


def test_r7_the_page_loads_the_entry_point_which_renders_the_app():
    assert '<script type="module" src="/src/main.tsx"></script>' in _text("index.html.tmpl")
    assert "<title>demo</title>" in _text("index.html.tmpl") and '<div id="root"></div>' in _text("index.html.tmpl")
    main = (SKELETON / "src/main.tsx").read_text(encoding="utf-8")
    assert 'import { App } from "./App";' in main and 'document.getElementById("root")' in main
    assert "export function App()" in (SKELETON / "src/App.tsx").read_text(encoding="utf-8")


def test_r7_the_lint_settings_have_the_rules_of_hooks():
    assert "reactHooks.configs.flat.recommended" in (SKELETON / "eslint.config.js").read_text(encoding="utf-8")


# --- the gate's checks on the skeleton's files ---------------------------------------------------------------------

@pytest.mark.parametrize("path", ["vitest.config.ts", "vitest.acceptance.config.ts", "vitest.setup.ts",
                                  "vite.config.ts", "tsconfig.json", "eslint.config.js", "package.json"])
def test_r7_every_settings_file_of_the_skeleton_is_one_the_tamper_checks_watch(path):
    assert is_test_config(path) and (SKELETON / path).is_file() or (SKELETON / (path + ".tmpl")).is_file()
    assert is_test_config(path)


def test_r7_switching_the_tests_from_jsdom_is_a_test_settings_change():
    before = _text("vitest.config.ts.tmpl")
    [finding] = config_findings("vitest.config.ts", before, before.replace('"jsdom"', '"node"'))
    assert finding["kind"] == "test_config_changed"


COMPONENT_TEST = (SKELETON / "tests/App.test.tsx").read_text(encoding="utf-8")


def test_r7_a_component_test_that_loses_an_assertion_is_found():
    weaker = COMPONENT_TEST.replace('  expect(screen.getByText(`Version ${version}`)).toBeInTheDocument();\n', "")
    assert weaker != COMPONENT_TEST
    assert "assertions_removed" in [f["kind"] for f in compare("tests/App.test.tsx", COMPONENT_TEST, weaker)]


def test_r7_a_component_test_that_is_skipped_is_found():
    skipped = COMPONENT_TEST.replace('test("the app', 'test.skip("the app')
    assert "skip_added" in [f["kind"] for f in compare("tests/App.test.tsx", COMPONENT_TEST, skipped)]


def test_r7_a_new_component_test_that_asserts_nothing_is_found():
    empty = ('import { render } from "@testing-library/react";\nimport { test } from "vitest";\n\n'
             'import { App } from "../src/App";\n\ntest("renders", () => {\n  render(<App />);\n});\n')
    assert [f["kind"] for f in compare("tests/Empty.test.tsx", None, empty)] == ["test_without_assertion"]


def test_r7_the_skeletons_own_component_test_is_clean():
    assert compare("tests/App.test.tsx", None, COMPONENT_TEST) == []
