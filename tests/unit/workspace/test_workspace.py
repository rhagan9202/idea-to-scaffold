"""What a repository of components is scaffolded with (idea_to_scaffold.workspace), R2."""
from __future__ import annotations

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.components import Component, parse_components
from idea_to_scaffold.workspace import RUNTIMES, component_readme, component_variables, pnpm_workspace, skeleton_files

WEB = Component("web", "apps/web", "typescript", {"test": "pnpm test"}, "react")
API = Component("api", "apps/api", "python", {"test": "uv run pytest"})
LIB = Component("shared-types", "packages/shared", "typescript", {"test": "pnpm test"})
BASE = {"name": "Streak", "slug": "streak", "summary": "A habit tracker.", "module": "streak", "runtime": "3.12",
        "runtime_nodot": "312", "acceptance": "tests/acceptance", "its_source": "git+https://example.test/its@abc",
        "cmd_test": "true"}


# --- a component's framework -------------------------------------------------------------------------------------

def _web(**changes):
    entry = {"path": "apps/web", "language": "typescript", "commands": {"test": "pnpm test"}}
    entry.update(changes)
    return {"web": entry}


@pytest.mark.parametrize("written, framework", [("react", "react"), (" React ", "react"), ("fastapi", "fastapi"),
                                                ("", ""), (None, "")])
def test_r2_a_component_can_name_its_framework(written, framework):
    found = parse_components(_web(framework=written))
    assert found.problems == [] and found.items[0].framework == framework


def test_r2_a_component_without_a_framework_has_none():
    found = parse_components(_web())
    assert found.items == [Component("web", "apps/web", "typescript", {"test": "pnpm test"})]
    assert found.items[0].framework == ""


@pytest.mark.parametrize("written", [3, True, ["react"], {"name": "react"}, 1.5])
def test_r2_a_framework_that_is_not_text_is_a_problem(written):
    found = parse_components(_web(framework=written))
    assert found.items == []
    assert found.problems == [f"components.web.framework must be text, not {type(written).__name__}"]


@pytest.mark.parametrize("written", ["re act", "react\nvue", "a/b", "x" * 41])
def test_r2_a_framework_that_is_not_one_plain_name_is_a_problem(written):
    found = parse_components(_web(framework=written))
    assert found.items == []
    assert found.problems == [f"components.web.framework {written!r} must be one name (react, fastapi)"]


# --- pnpm-workspace.yaml -----------------------------------------------------------------------------------------

def test_r2_the_workspace_file_lists_the_typescript_components_each_with_its_own_lockfile():
    text = pnpm_workspace([WEB, API, LIB])
    assert text is not None
    assert yaml.safe_load(text) == {"packages": ["apps/web", "packages/shared"], "sharedWorkspaceLockfile": False}
    assert text.startswith("# ") and text.endswith("sharedWorkspaceLockfile: false\n")
    assert '  - "apps/web"\n  - "packages/shared"\n' in text


@pytest.mark.parametrize("components", [[], [API], [API, Component("jobs", "jobs", "python", {"test": "t"})]])
def test_r2_a_repository_with_no_typescript_component_gets_no_workspace_file(components):
    assert pnpm_workspace(components) is None


_FOLDER = st.text(alphabet="abcXYZ019-_. #:'\"{}[]&*!|>%@`,é", min_size=1, max_size=8).filter(
    lambda s: s.strip() and s.strip() not in (".", ".."))


@given(st.lists(st.lists(_FOLDER, min_size=1, max_size=3).map("/".join), min_size=1, max_size=4, unique=True))
def test_r2_property_the_workspace_file_is_yaml_that_names_exactly_the_paths(paths):
    components = [Component(f"c{i}", path, "typescript", {"test": "t"}) for i, path in enumerate(paths)]
    text = pnpm_workspace(components)
    assert text is not None and yaml.safe_load(text)["packages"] == paths


# --- what a component's skeleton is filled in with ---------------------------------------------------------------

def test_r2_a_component_is_named_for_the_project_and_itself():
    web = component_variables(BASE, WEB)
    assert (web["slug"], web["module"]) == ("streak-web", "streak_web")
    lib = component_variables(BASE, LIB)
    assert (lib["slug"], lib["module"]) == ("streak-shared-types", "streak_shared_types")


def test_r2_a_component_gets_its_languages_runtime_not_the_packages():
    assert RUNTIMES == {"python": "3.12", "typescript": "22"}
    assert (component_variables(BASE, WEB)["runtime"], component_variables(BASE, WEB)["runtime_nodot"]) == ("22", "22")
    api = component_variables({**BASE, "runtime": "22", "runtime_nodot": "22"}, API)
    assert (api["runtime"], api["runtime_nodot"]) == ("3.12", "312")


def test_r2_a_components_held_out_folder_is_its_own_and_the_rest_is_the_packages():
    web = component_variables({**BASE, "acceptance": "checks/held-out"}, WEB)
    assert web["acceptance"] == "tests/acceptance"
    assert (web["name"], web["summary"], web["its_source"]) == ("Streak", "A habit tracker.", BASE["its_source"])


def test_r2_the_packages_own_variables_are_left_as_they_were():
    before = dict(BASE)
    component_variables(BASE, WEB)
    assert BASE == before


# --- which of a skeleton's files a component gets ----------------------------------------------------------------

def test_r2_a_component_gets_its_skeleton_without_the_repository_wide_files():
    files = [".github/workflows/ci.yml", ".github/workflows/its-gate.yml", ".gitignore", "package.json.tmpl",
             "pnpm-lock.yaml", "src/App.tsx", "tests/App.test.tsx", "src/.github/notes.md", ".githubx/keep"]
    assert skeleton_files(files) == ["package.json.tmpl", "pnpm-lock.yaml", "src/App.tsx", "tests/App.test.tsx",
                                     "src/.github/notes.md", ".githubx/keep"]


def test_r2_no_files_is_no_files():
    assert skeleton_files([]) == []


def test_r2_a_components_readme_names_it_and_the_project():
    base = {"slug": "streak", "name": "Streak"}
    assert component_readme(base, API) == "# streak-api\n\nThe `api` component of Streak.\n"
    assert component_readme(base, LIB) == "# streak-shared-types\n\nThe `shared-types` component of Streak.\n"
