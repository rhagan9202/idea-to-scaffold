"""Which components' checks a change runs, and what those checks are (idea_to_scaffold.components), R4."""
from __future__ import annotations

import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.components import Component, ComponentCheck, component_checks, is_doc, select, touched

WEB = Component("web", "apps/web", "typescript", {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test",
                                                  "lint": "pnpm lint", "typecheck": "pnpm tsc --noEmit",
                                                  "acceptance": "pnpm playwright test"})
API = Component("api", "apps/api", "python", {"test": "uv run pytest", "lint": "uv run ruff check ."})
JOBS = Component("jobs", "jobs", "python", {"setup": "uv sync", "test": "uv run pytest"})
ALL = [WEB, API, JOBS]


def _select(*paths: str):
    return select(touched(paths, ALL), ALL)


# --- documentation -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", [
    "README.md", "CHANGELOG.md", "docs/guide.md", "docs/planning/07-backlog.md", "docs/diagram.png", "docs/api/openapi.yaml",
    "docs", "notes/ideas.md", "README.MD", "Docs/guide.txt", "DOCS/x", "./docs/x", "a/b/c.Md", "docs//x",
])
def test_r4_markdown_and_the_docs_folder_are_documentation(path):
    assert is_doc(path) is True


@pytest.mark.parametrize("path", [
    "package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", "pyproject.toml", "uv.lock", "Dockerfile", ".github/workflows/ci.yml",
    "docs.py", "documentation/x.txt", "src/docs/x.py", "README", "README.md.bak", "md", "x.mdx", "readme.markdown",
    "../docs/x.md", "docs/../package.json", "", ".", "/",
])
def test_r4_anything_else_is_not_documentation(path):
    assert is_doc(path) is False


# --- which components run ----------------------------------------------------------------------------------------

def test_r4_a_change_inside_components_runs_only_those():
    chosen = _select("apps/api/app/main.py", "apps/api/tests/test_main.py")
    assert chosen.names == ["api"]
    assert chosen.reasons == {"api": "apps/api/app/main.py and 1 more changed"}
    assert chosen.everything is None


def test_r4_components_run_in_the_order_they_are_declared():
    chosen = _select("jobs/run.py", "apps/web/src/App.tsx")
    assert chosen.names == ["web", "jobs"]
    assert chosen.reasons == {"web": "apps/web/src/App.tsx changed", "jobs": "jobs/run.py changed"}


def test_r4_a_reason_counts_the_other_files():
    chosen = _select("jobs/a.py", "jobs/b.py", "jobs/c.py")
    assert chosen.reasons == {"jobs": "jobs/a.py and 2 more changed"}


@pytest.mark.parametrize("paths", [
    ["README.md"], ["docs/guide.md", "CHANGELOG.md"], ["docs/planning/07-backlog.md"], ["docs/diagram.png"],
])
def test_r4_a_change_to_documentation_alone_runs_no_component(paths):
    chosen = _select(*paths)
    assert (chosen.names, chosen.reasons, chosen.everything) == ([], {}, None)


def test_r4_documentation_beside_a_component_change_adds_nothing():
    chosen = _select("README.md", "apps/web/src/App.tsx", "docs/guide.md")
    assert chosen.names == ["web"] and chosen.everything is None


@pytest.mark.parametrize("path", ["pnpm-lock.yaml", "package.json", ".github/workflows/ci.yml", "scripts/build.sh",
                                  "../shared/x.py", "docs/../package.json"])
def test_r4_any_other_file_outside_the_components_runs_every_component(path):
    chosen = _select(path)
    assert chosen.names == ["web", "api", "jobs"]
    assert chosen.everything == path
    assert chosen.reasons == dict.fromkeys(["web", "api", "jobs"], f"{path} is outside every component")


def test_r4_the_first_outside_file_is_the_one_named():
    chosen = _select("README.md", "apps/web/x.ts", "uv.lock", "package.json")
    assert chosen.everything == "uv.lock"
    assert chosen.reasons["web"] == "uv.lock is outside every component"  # one reason for all, even a touched one


def test_r4_nothing_changed_runs_nothing():
    chosen = _select()
    assert (chosen.names, chosen.reasons, chosen.everything) == ([], {}, None)


def test_r4_with_no_components_nothing_is_selected():
    chosen = select(touched(["package.json", "src/x.py"], []), [])
    assert (chosen.names, chosen.reasons, chosen.everything) == ([], {}, None)


def test_r4_a_selection_cannot_be_reassigned():
    with pytest.raises(dataclasses.FrozenInstanceError):
        _select("jobs/a.py").everything = "x"  # type: ignore[misc]


# --- the checks --------------------------------------------------------------------------------------------------

def test_r4_each_selected_component_runs_its_own_checks_in_its_own_folder():
    assert component_checks(_select("apps/web/src/App.tsx", "apps/api/app/main.py")) == [
        ComponentCheck("web", "apps/web", "test", "pnpm test"),
        ComponentCheck("web", "apps/web", "lint", "pnpm lint"),
        ComponentCheck("web", "apps/web", "typecheck", "pnpm tsc --noEmit"),
        ComponentCheck("api", "apps/api", "test", "uv run pytest"),
        ComponentCheck("api", "apps/api", "lint", "uv run ruff check ."),
    ]


def test_r4_setup_and_acceptance_are_not_among_the_checks_unless_asked_for():
    names = [c.name for c in component_checks(_select("apps/web/x.ts"))]
    assert names == ["test", "lint", "typecheck"]
    assert component_checks(_select("apps/web/x.ts"), "setup") == [
        ComponentCheck("web", "apps/web", "setup", "pnpm install --frozen-lockfile")]
    assert component_checks(_select("apps/web/x.ts"), "acceptance") == [
        ComponentCheck("web", "apps/web", "acceptance", "pnpm playwright test")]


def test_r4_a_command_a_component_does_not_set_is_not_run():
    assert component_checks(_select("jobs/a.py")) == [ComponentCheck("jobs", "jobs", "test", "uv run pytest")]
    assert component_checks(_select("apps/api/x.py"), "setup") == []
    assert component_checks(_select("apps/api/x.py"), "setup", "acceptance") == []


def test_r4_a_command_that_is_only_true_is_not_run():
    quiet = Component("quiet", "quiet", "python", {"test": "pytest", "lint": "true", "typecheck": " true "})
    chosen = select(touched(["quiet/x.py"], [quiet]), [quiet])
    assert component_checks(chosen) == [ComponentCheck("quiet", "quiet", "test", "pytest")]


def test_r4_checks_are_asked_for_in_the_order_given():
    checks = component_checks(_select("apps/web/x.ts"), "lint", "test")
    assert [c.name for c in checks] == ["lint", "test"]


def test_r4_a_check_shows_as_component_and_name():
    check = ComponentCheck("web", "apps/web", "test", "pnpm test")
    assert check.label == "web:test"
    with pytest.raises(dataclasses.FrozenInstanceError):
        check.command = "true"  # type: ignore[misc]


def test_r4_documentation_alone_runs_no_check():
    assert component_checks(_select("README.md")) == []


def test_r4_an_outside_file_runs_every_components_checks():
    assert [c.label for c in component_checks(_select("pnpm-lock.yaml"))] == [
        "web:test", "web:lint", "web:typecheck", "api:test", "api:lint", "jobs:test"]


# --- properties --------------------------------------------------------------------------------------------------

_part = st.sampled_from(["apps", "web", "api", "jobs", "docs", "src", "x.ts", "README.md", "package.json", "..", "a.md"])
_paths = st.lists(st.lists(_part, min_size=1, max_size=4).map("/".join), max_size=8)


@given(_paths)
def test_r4_a_selection_is_all_components_or_exactly_the_touched_ones(paths):
    found = touched(paths, ALL)
    chosen = select(found, ALL)
    risky = [p for p in found.outside if not is_doc(p)]
    if risky:
        assert chosen.names == [c.name for c in ALL] and chosen.everything == risky[0]
    else:
        assert chosen.names == found.names and chosen.everything is None
    assert list(chosen.reasons) == chosen.names and all(chosen.reasons.values())
    assert set(found.names) <= set(chosen.names)  # a touched component is never left out


@given(_paths, _paths)
def test_r4_changing_more_never_runs_less(paths, more):
    fewer = select(touched(paths, ALL), ALL).names
    wider = select(touched(paths + more, ALL), ALL).names
    assert set(fewer) <= set(wider)


@given(_paths)
def test_r4_every_check_belongs_to_a_selected_component_and_runs_a_command_it_set(paths):
    chosen = select(touched(paths, ALL), ALL)
    by_name = {c.name: c for c in ALL}
    checks = component_checks(chosen)
    assert [c.component for c in checks] == sorted((c.component for c in checks), key=chosen.names.index)
    for check in checks:
        component = by_name[check.component]
        assert check.component in chosen.names and check.path == component.path
        assert component.commands[check.name] == check.command and check.name in ("test", "lint", "typecheck")
    assert {c.component for c in checks} == set(chosen.names)  # every selected component has a test to run
