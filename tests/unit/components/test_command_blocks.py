"""The generated command blocks for a package with components: CI's steps and the lists agents read (R2)."""
from __future__ import annotations

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.blocks import LINE_RE, component_ci_lines, component_command_lines
from idea_to_scaffold.components import Component

WEB = Component("web", "apps/web", "typescript",
                {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test", "lint": "pnpm lint",
                 "typecheck": "pnpm typecheck", "acceptance": "pnpm exec vitest run --config held.ts"}, "react")
API = Component("api", "apps/api", "python", {"test": "uv run pytest"})


def _steps(components: list[Component]) -> list[dict]:
    return yaml.safe_load("\n".join(component_ci_lines(components)) or "[]")


def test_r2_ci_runs_each_components_commands_in_its_folder_in_order():
    assert component_ci_lines([WEB, API]) == [
        '- name: "web: setup"',
        "  run: pnpm install --frozen-lockfile",
        '  working-directory: "apps/web"',
        '- name: "web: lint"',
        "  run: pnpm lint",
        '  working-directory: "apps/web"',
        '- name: "web: typecheck"',
        "  run: pnpm typecheck",
        '  working-directory: "apps/web"',
        '- name: "web: test"',
        "  run: pnpm test",
        '  working-directory: "apps/web"',
        '- name: "api: test"',
        "  run: uv run pytest",
        '  working-directory: "apps/api"',
    ]


def test_r2_ci_never_runs_a_components_held_out_tests():
    assert all("held.ts" not in line and "acceptance" not in line for line in component_ci_lines([WEB]))


@pytest.mark.parametrize("empty", ["true", " true ", "", "  "])
def test_r2_ci_leaves_out_a_command_that_does_nothing(empty):
    quiet = Component("api", "apps/api", "python", {"setup": empty, "test": "uv run pytest", "lint": empty})
    assert [step["name"] for step in _steps([quiet])] == ["api: test"]


def test_r2_no_components_is_no_steps_and_no_lines():
    assert component_ci_lines([]) == [] and component_command_lines([]) == []


def test_r2_ci_quotes_what_yaml_would_misread():
    odd = Component("api", "123", "python", {"test": "echo 'a: b' # not a comment"})
    assert _steps([odd]) == [{"name": "api: test", "run": "echo 'a: b' # not a comment", "working-directory": "123"}]


def test_r2_agents_are_told_each_components_commands_and_where_they_run():
    assert component_command_lines([WEB, API]) == [
        "- **web** (`apps/web`, typescript, react), from that folder:",
        "  - **Setup:** `pnpm install --frozen-lockfile`",
        "  - **Test:** `pnpm test`",
        "  - **Lint:** `pnpm lint`",
        "  - **Typecheck:** `pnpm typecheck`",
        "- **api** (`apps/api`, python), from that folder:",
        "  - **Test:** `uv run pytest`",
    ]


def test_r2_agents_arent_told_a_components_held_out_command():
    assert not [line for line in component_command_lines([WEB]) if "held.ts" in line or "Acceptance" in line]


def test_r2_a_command_with_backticks_gets_a_longer_fence():
    ticks = Component("api", "apps/api", "python", {"test": "echo `date`"})
    assert component_command_lines([ticks])[1] == "  - **Test:** `` echo `date` ``"


def test_r2_a_components_heading_is_not_read_as_a_command_line():
    """`adopt` and `disagreements` read `- **Name:** `cmd`` lines: a component's heading must never be one."""
    assert LINE_RE.match(component_command_lines([WEB])[0]) is None


_names = st.from_regex(r"[a-z][a-z0-9]{0,8}", fullmatch=True)
_commands = st.text(st.characters(codec="utf-8", exclude_categories=["Cc", "Cs", "Zl", "Zp"]), min_size=1, max_size=40)
_paths = st.lists(st.from_regex(r"[A-Za-z0-9 ._:#-]{1,10}", fullmatch=True).filter(lambda s: s.strip() not in ("", ".", "..")),
                  min_size=1, max_size=3).map("/".join)


@given(_names, _paths, _commands)
def test_r2_property_the_steps_are_yaml_that_says_exactly_what_was_set(name, path, command):
    component = Component(name, path, "python", {"test": command})
    expected = [] if command.strip() in ("", "true") else [
        {"name": f"{name}: test", "run": command, "working-directory": path}]
    assert _steps([component]) == expected


@pytest.mark.parametrize("command", ["0", "null", "yes", "~", "1.5", "2026-12-03", "a\nb", "ünï ✓ 😀", "x: y", "[a]"])
def test_r2_a_command_yaml_would_read_as_something_else_is_quoted(command):
    component = Component("api", "apps/api", "python", {"test": command})
    assert _steps([component])[0]["run"] == command


def test_r2_a_quoted_command_keeps_its_letters_readable():
    component = Component("api", "apps/api", "python", {"test": "echo ✓: done"})
    assert component_ci_lines([component])[1] == '  run: "echo ✓: done"'
