"""The components a backlog item names, and whether it may (idea_to_scaffold.components, backlog), R3."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.backlog import parse_backlog
from idea_to_scaffold.components import item_problems, parse_components, parse_names


def _declared(*names: str):
    return parse_components({name: {"path": f"apps/{name}", "language": "python", "commands": {"test": "t"}}
                             for name in names})


NONE = parse_components(None)


# --- reading the field -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, names", [
    ("web", ["web"]),
    ("web, api", ["web", "api"]),
    ("web,api", ["web", "api"]),
    ("`web`, `api`", ["web", "api"]),
    ("`web, api`", ["web", "api"]),
    ("web api", ["web", "api"]),
    ("  web ,  api  ", ["web", "api"]),
    ("web, api, web", ["web", "api"]),          # named once, however often it is written
    ("api, web", ["api", "web"]),               # in the order written
    ("web,, api,", ["web", "api"]),
    ("Web", ["Web"]),                           # kept as written: validate says it isn't a component
    ("admin-ui", ["admin-ui"]),
    ("web, none", ["web"]),                     # a dash or `none` beside a name is no name
    ("-, api", ["api"]),
])
def test_r3_the_components_field_is_a_list_of_names(value, names):
    assert parse_names(value) == names


@pytest.mark.parametrize("value", ["", "   ", "—", "-", "–", "none", "None", "n/a", "N/A", "``", ",", " , "])
def test_r3_an_empty_components_field_names_none(value):
    assert parse_names(value) == []


@given(st.text(max_size=40))
def test_r3_names_never_hold_what_separates_them(value):
    names = parse_names(value)
    assert len(set(names)) == len(names)
    for name in names:
        assert name and "," not in name and "`" not in name and name == "".join(name.split())


@given(st.text(max_size=40))
def test_r3_names_read_back_as_themselves(value):
    names = parse_names(value)
    assert parse_names(", ".join(names)) == names
    assert parse_names(" ".join(f"`{name}`" for name in names)) == names


ITEM = "### T-1.1 — Store\n- **Status:** todo\n{line}\n- **Satisfies:** FR-001\n\n### T-1.2 — Next\n- **Status:** todo\n"


@pytest.mark.parametrize("line, names", [
    ("- **Components:** web, api", ["web", "api"]),
    ("- **Components:** `web`", ["web"]),
    ("- **Components:** web   # the front end only", ["web"]),
    ("- **Components:** —", []),
    ("- **components:** api", ["api"]),
    ("", []),
])
def test_r3_a_backlog_item_names_its_components(line, names):
    first, second = parse_backlog(ITEM.format(line=line))
    assert first.components == names and first.to_dict()["components"] == names
    assert second.components == []  # never read from the item above


# --- whether an item may name them -------------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["proposed", "todo", "in-progress", "blocked", "done", "dropped", ""])
@pytest.mark.parametrize("named", [["web"], ["api", "web"], ["web", "api"]])
def test_r3_an_item_that_names_declared_components_is_fine(status, named):
    assert item_problems(named, status, _declared("web", "api")) == []


@pytest.mark.parametrize("status", ["todo", "in-progress", "blocked"])
def test_r3_an_open_item_must_name_its_components(status):
    assert item_problems([], status, _declared("web", "api")) == [
        "has no Components: name the components it belongs to (web, api)"]


@pytest.mark.parametrize("status", ["proposed", "done", "dropped"])
def test_r3_an_item_that_is_not_open_need_not_name_any(status):
    assert item_problems([], status, _declared("web", "api")) == []


def test_r3_an_item_with_an_unreadable_status_must_name_its_components():
    """A status validate can't read is reported on its own; the item is held to the rule until it is fixed."""
    assert item_problems([], "doing", _declared("web")) == ["has no Components: name the components it belongs to (web)"]
    assert item_problems([], "", _declared("web")) == ["has no Components: name the components it belongs to (web)"]


@pytest.mark.parametrize("status", ["proposed", "todo", "in-progress", "blocked", ""])
def test_r3_an_unknown_component_is_a_problem(status):
    assert item_problems(["web", "db", "Web"], status, _declared("web", "api")) == [
        "Components names db, which package.yaml doesn't declare (the components are web, api)",
        "Components names Web, which package.yaml doesn't declare (the components are web, api)"]


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_r3_a_finished_item_keeps_the_names_it_had(status):
    """A component renamed or removed later doesn't make the history invalid."""
    assert item_problems(["old-name"], status, _declared("web")) == []


@pytest.mark.parametrize("status", ["proposed", "todo", "in-progress", "blocked", "done", "dropped", ""])
def test_r3_a_package_without_components_asks_for_none(status):
    assert item_problems([], status, NONE) == []


@pytest.mark.parametrize("status", ["proposed", "todo", "in-progress", "blocked", ""])
def test_r3_naming_components_in_a_package_that_declares_none_is_a_problem(status):
    assert item_problems(["web", "api"], status, NONE) == [
        "Components names web, api, but package.yaml declares no components"]


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_r3_a_finished_item_may_name_components_a_package_no_longer_has(status):
    assert item_problems(["web"], status, NONE) == []


def test_r3_a_component_that_is_declared_but_malformed_is_not_called_unknown():
    """Its own problem is reported once, by the manifest check, not again for every item that names it."""
    declared = parse_components({"web": {"path": "apps/web", "language": "typescript", "commands": {"test": "t"}},
                                 "api": {"path": "apps/api", "language": "rust", "commands": {"test": "t"}}})
    assert declared.names == ["web"] and declared.written == ["web", "api"]
    assert item_problems(["api"], "todo", declared) == []
    assert item_problems(["db"], "todo", declared) == [
        "Components names db, which package.yaml doesn't declare (the components are web, api)"]
    assert item_problems([], "todo", declared) == ["has no Components: name the components it belongs to (web, api)"]


def test_r3_only_names_written_as_text_count_as_written():
    declared = parse_components({"web": {"path": "w", "language": "python", "commands": {"test": "t"}}, 7: {}, "Bad": {}})
    assert declared.written == ["web", "Bad"]


def test_r3_components_that_are_all_malformed_still_ask_items_to_name_them():
    declared = parse_components({"api": {"path": "apps/api"}})
    assert declared.names == [] and item_problems([], "todo", declared) == [
        "has no Components: name the components it belongs to (api)"]
    assert item_problems(["api"], "todo", declared) == []


def test_r3_a_components_key_that_is_not_a_mapping_asks_items_for_nothing():
    declared = parse_components(["web"])
    assert declared.written == [] and item_problems([], "todo", declared) == []
    assert item_problems(["web"], "todo", declared) == []  # the manifest's problem is the one to fix first
