"""Which components a set of changed paths touches (idea_to_scaffold.components), R4."""
from __future__ import annotations

from dataclasses import dataclass

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.components import Component, changed_paths, component_of, touched

WEB = Component("web", "apps/web", "typescript", {"test": "t"})
API = Component("api", "apps/api", "python", {"test": "t"})
DOCS = Component("site", "site", "typescript", {"test": "t"})
ALL = [WEB, API, DOCS]


@pytest.mark.parametrize("path, component", [
    ("apps/web/src/App.tsx", WEB),
    ("apps/web/package.json", WEB),
    ("apps/api/app/main.py", API),
    ("site/index.html", DOCS),
    ("apps/web", WEB),                    # the folder itself: replaced by a file, a link or a submodule
    ("./apps/web/src/App.tsx", WEB),
    ("apps//web/src/App.tsx", WEB),
    ("apps/web/", WEB),
    ("Apps/Web/src/App.tsx", WEB),        # the same folder on Windows and macOS, so it counts everywhere
    ("apps/web/a b/ü.ts", WEB),
    ("apps/web/../web/x.ts", None),       # not a path git gives; never guessed at
])
def test_r4_a_path_inside_a_components_folder_belongs_to_it(path, component):
    assert component_of(path, ALL) == component


@pytest.mark.parametrize("path", [
    "README.md", "package.json", "pnpm-lock.yaml", "apps/README.md", "apps", "apps/webby/x.ts", "apps/web2/x.ts",
    "apps/we", "web/x.ts", "x/apps/web/y.ts", "sites/index.html", "site.md", "../apps/web/x.ts", "../x", "", ".", "/",
    "docs/planning/07-backlog.md",
])
def test_r4_a_path_outside_every_component_belongs_to_none(path):
    assert component_of(path, ALL) is None


def test_r4_with_no_components_every_path_belongs_to_none():
    assert component_of("apps/web/x.ts", []) is None


def test_r4_changed_paths_are_sorted_into_the_components_they_touch():
    found = touched(["apps/api/app/main.py", "README.md", "apps/web/src/App.tsx", "apps/api/tests/test_main.py",
                     "pnpm-lock.yaml"], ALL)
    assert found.by_component == {"web": ["apps/web/src/App.tsx"],
                                  "api": ["apps/api/app/main.py", "apps/api/tests/test_main.py"]}
    assert list(found.by_component) == ["web", "api"]  # in the order package.yaml declares them, not of the paths
    assert found.names == ["web", "api"]
    assert found.outside == ["README.md", "pnpm-lock.yaml"]


def test_r4_a_component_no_path_touches_is_not_listed():
    found = touched(["apps/api/x.py"], ALL)
    assert found.names == ["api"] and "web" not in found.by_component and found.outside == []


def test_r4_nothing_changed_touches_nothing():
    found = touched([], ALL)
    assert (found.by_component, found.outside, found.names) == ({}, [], [])


def test_r4_with_no_components_every_changed_path_is_outside():
    found = touched(["apps/web/x.ts", "README.md"], [])
    assert found.by_component == {} and found.outside == ["apps/web/x.ts", "README.md"]


def test_r4_a_path_given_twice_counts_once():
    found = touched(["apps/web/x.ts", "README.md", "apps/web/x.ts", "README.md"], ALL)
    assert found.by_component == {"web": ["apps/web/x.ts"]} and found.outside == ["README.md"]


def test_r4_paths_are_kept_as_they_were_given():
    found = touched(["./Apps/Web//x.ts", "./README.md"], ALL)
    assert found.by_component == {"web": ["./Apps/Web//x.ts"]} and found.outside == ["./README.md"]


def test_r4_touched_takes_any_iterable_once():
    found = touched(iter(["apps/web/x.ts", "apps/api/y.py"]), ALL)
    assert found.names == ["web", "api"]


@dataclass
class Change:
    path: str
    old_path: str | None = None


def test_r4_a_change_counts_for_where_a_file_was_and_where_it_is():
    changes = [Change("apps/api/client.py", "apps/web/client.py"), Change("README.md"), Change("apps/web/a.ts", "")]
    assert changed_paths(changes) == ["apps/api/client.py", "apps/web/client.py", "README.md", "apps/web/a.ts"]
    assert touched(changed_paths(changes), ALL).names == ["web", "api"]  # a file moved out of web touches web too


def test_r4_no_changes_are_no_paths():
    assert changed_paths([]) == []


# --- properties --------------------------------------------------------------------------------------------------

_part = st.sampled_from(["apps", "web", "api", "site", "src", "x.ts", "Web", "APPS", "a b", "..", ".", "", "we", "web2"])
_path = st.lists(_part, max_size=5).map("/".join)


def _inside(path: str, component: Component) -> bool:
    """The rule written the long way: the path, tidied, is the folder or starts with it and a slash."""
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if ".." in parts:
        return False
    tidy = "/".join(parts).casefold()
    folder = component.path.casefold()
    return tidy == folder or tidy.startswith(folder + "/")


@given(_path)
def test_r4_a_path_belongs_to_the_one_component_whose_folder_holds_it(path):
    holders = [c for c in ALL if _inside(path, c)]
    assert len(holders) <= 1
    assert component_of(path, ALL) == (holders[0] if holders else None)


@given(st.lists(_path, max_size=12))
def test_r4_every_changed_path_lands_in_exactly_one_place(paths):
    found = touched(paths, ALL)
    placed = [p for group in found.by_component.values() for p in group] + found.outside
    assert sorted(placed) == sorted(set(paths))  # each path once, none lost, none invented
    assert all(found.by_component.values())       # no component listed with nothing in it
    assert found.names == [c.name for c in ALL if c.name in found.by_component]
    for name, group in found.by_component.items():
        assert all(component_of(p, ALL).name == name for p in group)
    assert all(component_of(p, ALL) is None for p in found.outside)
    assert found.outside == [p for p in dict.fromkeys(paths) if component_of(p, ALL) is None]  # in the order given


@given(st.sampled_from(ALL), st.lists(st.sampled_from(["src", "x.ts", "a b", "web", "apps"]), max_size=4))
def test_r4_anything_under_a_components_folder_touches_it(component, rest):
    assert component_of("/".join([component.path, *rest]), ALL) == component


def test_r4_what_was_touched_cannot_be_reassigned():
    import dataclasses

    found = touched(["apps/web/x.ts"], ALL)
    with pytest.raises(dataclasses.FrozenInstanceError):
        found.outside = ["README.md"]  # type: ignore[misc]
