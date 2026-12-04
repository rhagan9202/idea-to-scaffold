"""`its new --stack fullstack`: a blank plan for a web front end and an API in one repository (R2)."""
from __future__ import annotations

import json

import pytest
import yaml

from idea_to_scaffold.backlog import load_backlog
from idea_to_scaffold.cli import main
from idea_to_scaffold.components import Component, parse_components
from idea_to_scaffold.package import (
    E2E_ACCEPTANCE,
    E2E_SETUP,
    FULLSTACK,
    STACKS,
    Package,
    fullstack_backlog,
    fullstack_components,
    new_package,
)
from idea_to_scaffold.stacks import skeleton, stack_commands
from idea_to_scaffold.workspace import RUNTIMES

WEB = Component("web", "apps/web", "typescript",
                {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test", "lint": "pnpm typecheck && pnpm lint"},
                "react")
API = Component("api", "apps/api", "python",
                {"setup": "uv sync", "test": "uv run pytest", "lint": "uv run ruff check ."})


@pytest.fixture(params=["lite", "full"])
def manifest(request, tmp_path) -> dict:
    new_package(tmp_path / "plan", request.param, "fullstack")
    return yaml.safe_load((tmp_path / "plan/package.yaml").read_text(encoding="utf-8"))


def test_r2_fullstack_is_a_stack_its_new_can_fill_in():
    assert STACKS == ("python", "node", "typescript", "react", "fullstack")


def test_r2_a_fullstack_plan_declares_a_react_web_component_and_a_python_api(manifest):
    found = parse_components(manifest["components"])
    assert found.problems == [] and found.items == [WEB, API]


def test_r2_each_component_has_a_skeleton_and_that_skeletons_commands():
    for name, _, language, framework in FULLSTACK:
        assert language in RUNTIMES and skeleton(language, framework) in ("react", "python"), name
    text = "components:\n" + fullstack_components()
    for component in parse_components(yaml.safe_load(text)["components"]).items:
        wanted = stack_commands(skeleton(component.language, component.framework))
        assert component.commands == {k: wanted[k] for k in ("setup", "test", "lint")}
        assert "acceptance" not in component.commands  # nothing runs a component's held-out tests yet


def test_r8_a_fullstack_plans_own_commands_are_the_end_to_end_tests(manifest):
    assert manifest["commands"] == {"setup": "cd e2e && pnpm install --ignore-workspace --frozen-lockfile",
                                    "test": "true", "lint": "true",
                                    "acceptance": "cd e2e && pnpm exec playwright test", "run": ""}
    assert (E2E_SETUP, E2E_ACCEPTANCE) == (manifest["commands"]["setup"], manifest["commands"]["acceptance"])


def test_r2_a_fullstack_plans_stack_names_both_languages(manifest):
    assert manifest["stack"] == {"language": "typescript, python", "runtime": "22, 3.12", "framework": "react",
                                 "package_manager": "pnpm, uv", "test": "vitest, pytest", "lint": "eslint, ruff"}


def test_r2_the_rest_of_the_manifest_is_the_blank_plans(tmp_path):
    new_package(tmp_path / "full", "lite", "fullstack")
    new_package(tmp_path / "python", "lite", "python")
    full = yaml.safe_load((tmp_path / "full/package.yaml").read_text())
    python = yaml.safe_load((tmp_path / "python/package.yaml").read_text())
    assert set(full) - set(python) == {"components"}
    for key in set(python) - {"stack", "commands"}:
        assert full[key] == python[key], key
    text = (tmp_path / "full/package.yaml").read_text()
    assert text.index("\ncommands:\n") < text.index("\ncomponents:\n") < text.index("\nartifacts:\n")
    assert "\n\n\n" not in text and text.endswith("\n")


@pytest.mark.parametrize("stack", ["python", "node", "typescript", "react"])
def test_r2_a_plan_for_one_stack_declares_no_components(tmp_path, stack):
    new_package(tmp_path / "plan", "lite", stack)
    assert "components" not in yaml.safe_load((tmp_path / "plan/package.yaml").read_text())


def test_r2_the_package_reads_its_components_back(tmp_path):
    new_package(tmp_path / "plan", "lite", "fullstack")
    pkg = Package.load(tmp_path / "plan")
    assert pkg.components.items == [WEB, API] and pkg.components.problems == []


def test_r2_its_new_takes_the_fullstack_stack(tmp_path, capsys):
    assert main(["new", str(tmp_path / "plan"), "--stack", "fullstack", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["stack"] == "fullstack"
    assert main(["new", str(tmp_path / "said"), "--stack", "fullstack"]) == 0
    assert "for fullstack" in capsys.readouterr().out


def test_r2_validate_says_nothing_about_a_blank_fullstack_plans_components(tmp_path, capsys):
    """A blank plan isn't ready, but what `its new` wrote about its components and commands is in order."""
    for stack in ("fullstack", "python"):
        assert main(["new", str(tmp_path / stack), "--stack", stack]) == 0
    reports = {}
    for stack in ("fullstack", "python"):
        capsys.readouterr()
        main(["validate", str(tmp_path / stack), "--json"])
        reports[stack] = json.loads(capsys.readouterr().out)
    said = [line for line in reports["fullstack"]["errors"] + reports["fullstack"]["warnings"]
            if "component" in line.lower() or "commands." in line]
    assert said == [], said
    assert len(reports["fullstack"]["errors"]) == len(reports["python"]["errors"])


@pytest.mark.parametrize("profile", ["lite", "full"])
def test_r2_every_item_of_the_blank_backlog_names_both_components(tmp_path, profile):
    new_package(tmp_path / "plan", profile, "fullstack")
    items = load_backlog(Package.load(tmp_path / "plan"))
    assert len(items) >= 2 and all(item.components == ["web", "api"] for item in items)
    assert items[0].touches == ["apps/web/tests/", "apps/api/tests/"]


def test_r2_the_components_line_follows_each_status_line_and_nothing_else_changes():
    before = "### T-1.1 — A\n- **Status:** todo\n- **Touches:** `tests/`\n\n### T-1.2 — B\n- **Status:** proposed\n- **Touches:**\n"
    assert fullstack_backlog(before) == (
        "### T-1.1 — A\n- **Status:** todo\n- **Components:** web, api\n"
        "- **Touches:** `apps/web/tests/`, `apps/api/tests/`\n\n"
        "### T-1.2 — B\n- **Status:** proposed\n- **Components:** web, api\n- **Touches:**\n")
    assert fullstack_backlog("no items here\n") == "no items here\n"


@pytest.mark.parametrize("stack", ["python", "react"])
def test_r2_a_plan_for_one_stack_keeps_the_blank_backlog(tmp_path, stack):
    new_package(tmp_path / "plan", "lite", stack)
    text = (tmp_path / "plan/planning/07-backlog.md").read_text()
    assert "- **Components:**" not in text and "- **Touches:** `tests/`" in text
