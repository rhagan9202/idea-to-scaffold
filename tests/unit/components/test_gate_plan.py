"""The gate's plan with components: which checks, in which folders (checks, gate.Policy, components), R4."""
from __future__ import annotations

from dataclasses import dataclass

from idea_to_scaffold.backlog import parse_backlog
from idea_to_scaffold.checks import Check, checks_for
from idea_to_scaffold.components import Component, ComponentCheck, select, selection_for, touched
from idea_to_scaffold.gate import Policy

WEB = Component("web", "apps/web", "typescript", {"setup": "pnpm install", "test": "pnpm test", "lint": "pnpm lint"})
API = Component("api", "apps/api", "python", {"test": "uv run pytest", "lint": "uv run ruff check ."})
JOBS = Component("jobs", "jobs", "python", {"test": "uv run pytest"})
ITEM = parse_backlog("### T-1.1 — Store\n- **Status:** todo\n- **Verify:** `uv run pytest tests/test_store.py`\n")[0]


def test_r4_a_check_runs_at_the_package_root_unless_it_names_a_folder():
    assert Check("test", "pytest").folder == ""
    assert Check("web:test", "pnpm test", "apps/web").folder == "apps/web"


def test_r4_component_checks_follow_the_items_own_and_the_repository_wide_ones():
    plan = checks_for(None, ITEM, True, {"test": "make test", "lint": "make lint"}, components=[
        ComponentCheck("web", "apps/web", "test", "pnpm test"), ComponentCheck("api", "apps/api", "lint", "ruff check .")])
    assert plan == [Check("verify", "uv run pytest tests/test_store.py"), Check("test", "make test"),
                    Check("lint", "make lint"), Check("web:test", "pnpm test", "apps/web"),
                    Check("api:lint", "ruff check .", "apps/api")]


def test_r4_the_same_command_in_two_folders_is_two_checks():
    plan = checks_for(None, ITEM, None, {"test": "uv run pytest"}, components=[
        ComponentCheck("api", "apps/api", "test", "uv run pytest"), ComponentCheck("jobs", "jobs", "test", "uv run pytest")])
    assert plan == [Check("test", "uv run pytest"), Check("api:test", "uv run pytest", "apps/api"),
                    Check("jobs:test", "uv run pytest", "jobs")]


def test_r4_the_same_command_twice_in_one_folder_is_one_check():
    plan = checks_for(None, ITEM, None, {}, components=[
        ComponentCheck("api", "apps/api", "test", "make check"), ComponentCheck("api", "apps/api", "lint", "make check")])
    assert plan == [Check("api:test", "make check", "apps/api")]


def test_r4_without_components_the_plan_is_what_it_was():
    assert checks_for(None, ITEM, True, {"test": "pytest", "lint": "pytest"}) == [
        Check("verify", "uv run pytest tests/test_store.py"), Check("test", "pytest")]
    assert checks_for(None, ITEM, None, {"test": "pytest", "acceptance": "pytest tests/acceptance"}, acceptance=True) == [
        Check("test", "pytest"), Check("acceptance", "pytest tests/acceptance")]


def test_r4_the_gate_takes_components_from_the_integration_branchs_package_yaml():
    manifest = {"components": {
        "web": {"path": "apps/web", "language": "typescript", "commands": {"test": "pnpm test"}},
        "api": {"path": "apps/api", "language": "rust", "commands": {"test": "cargo test"}}}}
    policy = Policy.of(manifest, "main")
    assert policy.components == [Component("web", "apps/web", "typescript", {"test": "pnpm test"})]  # the well-formed
    assert Policy.of({}, "main").components == [] and Policy().components == []
    assert Policy.of({"components": ["web"]}, "main").components == []
    assert Policy.of("not a mapping", "main").components == []  # type: ignore[arg-type]


@dataclass
class Change:
    path: str
    old_path: str | None = None


def test_r4_a_branchs_changes_select_the_components_whose_checks_run():
    chosen = selection_for([Change("apps/api/app/main.py"), Change("README.md")], [WEB, API, JOBS])
    assert chosen == select(touched(["apps/api/app/main.py", "README.md"], [WEB, API, JOBS]), [WEB, API, JOBS])
    assert chosen.names == ["api"]


def test_r4_a_file_moved_out_of_a_component_selects_it_too():
    assert selection_for([Change("jobs/client.py", "apps/web/client.py")], [WEB, API, JOBS]).names == ["web", "jobs"]


def test_r4_a_selection_as_the_report_carries_it():
    assert selection_for([Change("apps/api/x.py"), Change("apps/api/y.py")], [WEB, API]).to_dict() == {
        "declared": ["web", "api"], "ran": ["api"], "reasons": {"api": "apps/api/x.py and 1 more changed"},
        "everything": None}
    assert selection_for([Change("uv.lock")], [WEB, API]).to_dict() == {
        "declared": ["web", "api"], "ran": ["web", "api"],
        "reasons": {"web": "uv.lock is outside every component", "api": "uv.lock is outside every component"},
        "everything": "uv.lock"}
    assert selection_for([Change("README.md")], [WEB, API]).to_dict() == {
        "declared": ["web", "api"], "ran": [], "reasons": {}, "everything": None}


def test_r4_the_plan_takes_its_settings_by_name_and_leaves_held_out_tests_out_unless_asked():
    plan = checks_for(None, ITEM, verify=None, commands={"test": "pytest", "acceptance": "pytest tests/acceptance"})
    assert plan == [Check("test", "pytest")]


def test_r4_reading_components_leaves_the_sandbox_setting_as_it_was():
    assert Policy.of({"gate": {"sandbox_network": True}}, "main").sandbox_network is True
    assert Policy.of({"gate": {"sandbox_network": "yes"}}, "main").sandbox_network is False
    assert Policy.of({}, "main").sandbox_network is False
