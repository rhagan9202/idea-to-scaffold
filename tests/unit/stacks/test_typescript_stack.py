"""The typescript stack: its names, its commands and a skeleton whose files agree with each other (R2)."""
from __future__ import annotations

import json
from pathlib import Path
from string import Template

import pytest
import yaml

from idea_to_scaffold.package import COMMAND_NOTES, STACK_FIELDS, STACKS
from idea_to_scaffold.stacks import TYPESCRIPT_SCRIPTS, skeleton_scripts, stack_commands, stack_name

SKELETON = Path(__file__).resolve().parents[3] / "src/idea_to_scaffold/templates/stacks/typescript"
VARIABLES = {"slug": "demo", "summary": "A demo.", "runtime": "22", "acceptance": "tests/acceptance"}


def _package_json() -> dict:
    return json.loads(Template((SKELETON / "package.json.tmpl").read_text(encoding="utf-8")).substitute(VARIABLES))


@pytest.mark.parametrize("language", ["typescript", "TypeScript", " ts ", "TS"])
def test_r2_typescript_and_ts_name_the_typescript_skeleton(language):
    assert stack_name(language) == "typescript"


def test_r2_the_stack_can_be_asked_for_and_fills_in_its_manifest_fields():
    assert "typescript" in STACKS
    assert STACK_FIELDS["typescript"] == {"language": "typescript", "runtime": "22", "package_manager": "pnpm",
                                          "test": "vitest", "lint": "eslint"}
    assert {name for stack, name in COMMAND_NOTES if stack == "typescript"} == {"test", "lint", "acceptance"}


@pytest.mark.parametrize("language", ["typescript", "ts"])
def test_r2_the_stacks_commands_are_pnpms_with_a_frozen_lockfile(language):
    assert stack_commands(language) == {
        "setup": "pnpm install --frozen-lockfile", "test": "pnpm test", "lint": "pnpm typecheck && pnpm lint",
        "acceptance": "pnpm exec vitest run --config vitest.acceptance.config.ts"}
    assert stack_commands(language, "checks/held-out") == stack_commands(language)  # the config names the folder


def test_r2_the_skeletons_scripts_are_the_ones_the_stacks_commands_run():
    assert skeleton_scripts("typescript") == skeleton_scripts("ts") == {
        "test": "vitest run", "lint": "eslint .", "typecheck": "tsc --noEmit"}
    assert skeleton_scripts("typescript") == _package_json()["scripts"]  # the template and stacks.py agree
    for script in ("test", "typecheck", "lint"):
        assert f"pnpm {script}" in " ".join(stack_commands("typescript").values())


def test_r2_the_scripts_handed_out_are_a_copy():
    skeleton_scripts("typescript")["test"] = "true"
    assert TYPESCRIPT_SCRIPTS["test"] == "vitest run" and skeleton_scripts("typescript")["test"] == "vitest run"


def test_other_stacks_scripts_are_as_they_were():
    assert skeleton_scripts("python") is None and skeleton_scripts("go") is None
    assert set(skeleton_scripts("node")) == {"test"} and skeleton_scripts("node")["test"].startswith("node --test ")


def test_r2_the_package_json_is_a_private_module_package_on_a_pinned_pnpm():
    data = _package_json()
    assert (data["name"], data["description"], data["private"], data["type"]) == ("demo", "A demo.", True, "module")
    assert data["engines"] == {"node": ">=22"} and data["packageManager"].startswith("pnpm@")
    assert set(data["devDependencies"]) == {"@eslint/js", "@types/node", "eslint", "typescript", "typescript-eslint",
                                            "vitest"}
    assert "dependencies" not in data


def test_r2_the_shipped_lockfile_locks_exactly_what_package_json_asks_for():
    """`pnpm install --frozen-lockfile` refuses a lockfile whose specifiers differ from package.json's."""
    locked = yaml.safe_load((SKELETON / "pnpm-lock.yaml").read_text(encoding="utf-8"))["importers"]["."]
    wanted = _package_json()["devDependencies"]
    assert {name: entry["specifier"] for name, entry in locked["devDependencies"].items()} == wanted
    assert "dependencies" not in locked
    assert all(entry["version"] for entry in locked["devDependencies"].values())


def test_r2_the_test_config_leaves_the_held_out_folder_out_and_the_acceptance_config_runs_only_it():
    tests = Template((SKELETON / "vitest.config.ts.tmpl").read_text(encoding="utf-8")).substitute(VARIABLES)
    held = Template((SKELETON / "vitest.acceptance.config.ts.tmpl").read_text(encoding="utf-8")).substitute(VARIABLES)
    assert 'include: ["tests/**/*.test.ts"]' in tests and '"tests/acceptance/**"],' in tests
    assert 'include: ["tests/acceptance/**/*.test.ts"]' in held and "exclude" not in held


def test_r2_the_compiler_is_strict_and_only_checks():
    options = json.loads((SKELETON / "tsconfig.json").read_text(encoding="utf-8"))["compilerOptions"]
    assert options["strict"] is True and options["noEmit"] is True and options["noUncheckedIndexedAccess"] is True
