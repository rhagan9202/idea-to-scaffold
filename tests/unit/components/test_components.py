"""Components in package.yaml: reading and checking them (idea_to_scaffold.components), R1."""
from __future__ import annotations

import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.components import COMMANDS, LANGUAGES, Component, parse_components


def _web(**changes):
    entry = {"path": "apps/web", "language": "typescript", "commands": {"test": "pnpm test"}}
    entry.update(changes)
    return {"web": entry}


def _problems(raw) -> list[str]:
    return parse_components(raw).problems


def test_r1_a_component_has_a_path_a_language_and_its_own_commands():
    commands = {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test", "lint": "pnpm lint",
                "typecheck": "pnpm tsc --noEmit", "acceptance": "pnpm playwright test"}
    found = parse_components({"web": {"path": "apps/web", "language": "typescript", "commands": commands},
                              "api": {"path": "apps/api", "language": "python", "commands": {"test": "uv run pytest"}}})
    assert found.problems == []
    assert found.items == [Component("web", "apps/web", "typescript", commands),
                           Component("api", "apps/api", "python", {"test": "uv run pytest"})]  # in the order written


def test_r1_the_languages_and_commands_are_the_ones_the_requirement_names():
    assert LANGUAGES == ("python", "typescript")
    assert COMMANDS == ("setup", "test", "lint", "typecheck", "acceptance")


@pytest.mark.parametrize("raw", [None, {}])
def test_r1_a_package_without_components_has_none_and_no_problem(raw):
    found = parse_components(raw)
    assert (found.items, found.problems) == ([], [])


@pytest.mark.parametrize("raw", [[], ["web"], "web", 3, True, [{"web": {}}]])
def test_r1_components_must_be_a_mapping(raw):
    found = parse_components(raw)
    assert found.items == []
    assert found.problems == ["components must be a mapping of name: {path, language, commands}, not "
                              + type(raw).__name__]


def test_r1_a_component_by_name():
    found = parse_components({**_web(), "api": {"path": "api", "language": "python", "commands": {"test": "t"}}})
    assert found.get("api") == Component("api", "api", "python", {"test": "t"})
    assert found.get("nope") is None
    assert found.names == ["web", "api"]


# --- names -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["web", "api", "web-app", "a", "api2", "x-1-y"])
def test_r1_a_name_is_lowercase_letters_digits_and_hyphens(name):
    assert _problems({name: _web()["web"]}) == []


@pytest.mark.parametrize("name", ["Web", "web app", "web_app", "-web", "web-", "web--app", "2web", "", "wéb", "web/app",
                                  "web\n"])
def test_r1_any_other_name_is_a_problem(name):
    found = parse_components({name: _web()["web"]})
    assert found.items == []
    assert found.problems == [f"components: the name {name!r} must be lowercase letters, digits and hyphens, "
                              "starting with a letter (web, api, admin-ui)"]


@pytest.mark.parametrize("name", [1, None, True, 1.5])
def test_r1_a_name_that_is_not_text_is_a_problem(name):
    assert _problems({name: _web()["web"]}) == [
        f"components: the name {name!r} must be lowercase letters, digits and hyphens, starting with a letter "
        "(web, api, admin-ui)"]


# --- the entry ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("entry", [None, "apps/web", ["apps/web"], 3])
def test_r1_a_component_must_be_a_mapping(entry):
    found = parse_components({"web": entry})
    assert found.items == []
    assert found.problems == ["components.web must be a mapping with path, language and commands, not "
                              + type(entry).__name__]


def test_r1_a_key_that_is_not_part_of_a_component_is_a_problem():
    found = parse_components(_web(comands={"lint": "x"}, port=3000))
    assert found.items == []
    assert found.problems == ["components.web: comands isn't a component setting (path, language, framework, commands)",
                              "components.web: port isn't a component setting (path, language, framework, commands)"]


def test_r1_every_problem_of_a_component_is_reported_at_once():
    assert _problems({"web": {}}) == ["components.web.path is required",
                                      "components.web.language is required: python or typescript",
                                      "components.web.commands is required, with at least test"]


def test_r1_a_good_component_is_kept_beside_a_bad_one():
    found = parse_components({**_web(), "api": {"path": "api"}})
    assert found.names == ["web"] and len(found.problems) == 2


# --- path --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("written, path", [
    ("apps/web", "apps/web"), ("web", "web"), ("apps/web/", "apps/web"), ("./apps/web", "apps/web"),
    ("apps//web", "apps/web"), ("  apps/web  ", "apps/web"), ("apps/./web", "apps/web"), ("a/b/c/d", "a/b/c/d"),
    (".config/web", ".config/web"), ("my app/web", "my app/web"),
])
def test_r1_a_path_is_kept_as_folders_from_the_repository_root(written, path):
    found = parse_components(_web(path=written))
    assert found.problems == [] and found.items[0].path == path


@pytest.mark.parametrize("written, why", [
    (None, "is required"),
    ("", "is required"),
    ("   ", "is required"),
    (3, "must be text, not int"),
    (["apps/web"], "must be text, not list"),
    (True, "must be text, not bool"),
    ("apps\\web", "'apps\\\\web' must use / between folders"),
    ("/apps/web", "'/apps/web' must be relative to the repository root"),
    ("C:/apps/web", "'C:/apps/web' must be relative to the repository root"),
    ("c:apps", "'c:apps' must be relative to the repository root"),
    ("~/apps/web", "'~/apps/web' must be relative to the repository root"),
    ("./~", "'./~' must be relative to the repository root"),       # what is left once `./` is dropped
    ("./C:/web", "'./C:/web' must be relative to the repository root"),
    (".//~/web", "'.//~/web' must be relative to the repository root"),
    (".", "'.' can't be the repository root: a component is a folder inside it"),
    ("./", "'./' can't be the repository root: a component is a folder inside it"),
    ("././/", "'././/' can't be the repository root: a component is a folder inside it"),
    ("../web", "'../web' can't leave the repository (..)"),
    ("apps/../web", "'apps/../web' can't leave the repository (..)"),
    ("apps/..", "'apps/..' can't leave the repository (..)"),
    (".git/web", "'.git/web' can't be inside .git"),
    (".GIT", "'.GIT' can't be inside .git"),
    ("apps/*", "'apps/*' must be one folder, not a pattern"),
    ("apps/web?", "'apps/web?' must be one folder, not a pattern"),
    ("apps/[web]", "'apps/[web]' must be one folder, not a pattern"),
    ("apps/web\nother", "'apps/web\\nother' must be one line"),
])
def test_r1_a_path_that_is_not_a_folder_inside_the_repository_is_a_problem(written, why):
    found = parse_components(_web(path=written))
    assert found.items == []
    assert found.problems == [f"components.web.path {why}"]


def test_r1_a_folder_named_like_git_but_deeper_is_fine():
    assert _problems(_web(path="apps/.git")) == []
    assert _problems(_web(path=".github/web")) == []


def _two(first: str, second: str):
    return {"web": {"path": first, "language": "typescript", "commands": {"test": "t"}},
            "api": {"path": second, "language": "python", "commands": {"test": "t"}}}


@pytest.mark.parametrize("first, second, problem", [
    ("apps/web", "apps/web", "components.api.path apps/web is the folder of components.web too"),
    ("apps/web", "apps/web/", "components.api.path apps/web is the folder of components.web too"),
    ("Apps/Web", "apps/web", "components.api.path apps/web is the folder of components.web too"),  # one folder on
    # Windows and macOS
    ("apps", "apps/api", "components.api.path apps/api is inside components.web (apps)"),
    ("apps/web/api", "apps/web", "components.api.path apps/web holds components.web (apps/web/api)"),
    ("APPS", "apps/api", "components.api.path apps/api is inside components.web (APPS)"),
])
def test_r1_two_components_cannot_share_a_folder(first, second, problem):
    found = parse_components(_two(first, second))
    assert found.names == ["web"]  # the first one written stands
    assert found.problems == [problem]


@pytest.mark.parametrize("first, second", [("apps/web", "apps/web2"), ("apps/web", "apps/api"), ("web", "webapi"),
                                           ("a/b", "a/bc/d"), ("a/b/c", "a/c/b")])
def test_r1_folders_that_only_share_a_prefix_of_their_names_do_not_overlap(first, second):
    assert _problems(_two(first, second)) == []


def test_r1_a_component_refused_for_another_reason_takes_no_folder():
    raw = _two("apps", "apps/api")
    raw["web"]["language"] = "rust"
    found = parse_components(raw)
    assert found.names == ["api"] and len(found.problems) == 1


# --- language ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("written, language", [("python", "python"), ("typescript", "typescript"),
                                               ("TypeScript", "typescript"), (" Python ", "python")])
def test_r1_a_language_is_python_or_typescript(written, language):
    found = parse_components(_web(language=written))
    assert found.problems == [] and found.items[0].language == language


@pytest.mark.parametrize("written, problem", [
    (None, "components.web.language is required: python or typescript"),
    ("", "components.web.language is required: python or typescript"),
    ("node", "components.web.language 'node' must be python or typescript"),
    ("ts", "components.web.language 'ts' must be python or typescript"),
    ("javascript", "components.web.language 'javascript' must be python or typescript"),
    (3, "components.web.language 3 must be python or typescript"),
    (["python"], "components.web.language ['python'] must be python or typescript"),
])
def test_r1_any_other_language_is_a_problem(written, problem):
    found = parse_components(_web(language=written))
    assert found.items == [] and found.problems == [problem]


# --- commands ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("commands", [None, {}])
def test_r1_commands_are_required(commands):
    assert _problems(_web(commands=commands)) == ["components.web.commands is required, with at least test"]


@pytest.mark.parametrize("commands", ["pnpm test", ["pnpm test"], 3])
def test_r1_commands_must_be_a_mapping(commands):
    assert _problems(_web(commands=commands)) == [
        f"components.web.commands must be a mapping (setup, test, lint, typecheck, acceptance), not "
        f"{type(commands).__name__}"]


@pytest.mark.parametrize("commands", [{"lint": "pnpm lint"}, {"test": ""}, {"test": "   "}, {"test": None}])
def test_r1_a_component_needs_a_test_command(commands):
    found = parse_components(_web(commands=commands))
    assert found.items == [] and found.problems == ["components.web.commands.test is required"]


def test_r1_a_command_that_is_not_one_of_the_five_is_a_problem():
    found = parse_components(_web(commands={"test": "t", "tests": "t", "run": "pnpm dev", 7: "x"}))
    assert found.items == []
    assert found.problems == [
        "components.web.commands.tests isn't a command (setup, test, lint, typecheck, acceptance)",
        "components.web.commands.run isn't a command (setup, test, lint, typecheck, acceptance)",
        "components.web.commands.7 isn't a command (setup, test, lint, typecheck, acceptance)"]


@pytest.mark.parametrize("value", [True, 3, ["pnpm", "test"], {"run": "pnpm test"}])
def test_r1_a_command_must_be_text(value):
    found = parse_components(_web(commands={"test": "t", "lint": value}))
    assert found.items == []
    assert found.problems == [f"components.web.commands.lint must be text, not {type(value).__name__}"]


def test_r1_an_empty_command_is_one_that_is_not_set():
    found = parse_components(_web(commands={"test": " pnpm test ", "lint": "", "typecheck": None, "setup": "  "}))
    assert found.problems == [] and found.items[0].commands == {"test": "pnpm test"}


def test_r1_commands_come_back_in_the_order_the_requirement_lists_them():
    written = {"acceptance": "a", "typecheck": "y", "lint": "l", "test": "t", "setup": "s"}
    assert list(parse_components(_web(commands=written)).items[0].commands) == list(COMMANDS)


def test_r1_a_component_cannot_be_changed_once_read():
    component = parse_components(_web()).items[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        component.path = "elsewhere"  # type: ignore[misc]


def test_r1_reading_does_not_change_what_was_written():
    raw = _web(path="./apps/web/", commands={"test": " t ", "lint": ""})
    before = repr(raw)
    parse_components(raw)
    assert repr(raw) == before


# --- properties --------------------------------------------------------------------------------------------------

_scalars = st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=12)
_keys = st.sampled_from(["path", "language", "commands", "test", "lint", "web", "api", "x"]) | st.text(max_size=6)
_anything = st.recursive(_scalars, lambda inner: st.lists(inner, max_size=4) | st.dictionaries(_keys, inner, max_size=4),
                         max_leaves=20)


@given(_anything)
def test_r1_nothing_written_under_components_makes_reading_raise(raw):
    found = parse_components(raw)
    assert all(isinstance(p, str) and p.startswith("components") for p in found.problems)
    assert found.items == [] or isinstance(raw, dict)


_segment = st.text(alphabet="abcXYZ019-_. ", min_size=1, max_size=5)
_paths = st.lists(st.sampled_from(["apps", "web", "api", "..", ".", "", ".git", "A", "a b", "*", "C:", "~"]) | _segment,
                  max_size=4).map("/".join) | st.text(max_size=10)
_entry = st.fixed_dictionaries({
    "path": _paths,
    "language": st.sampled_from(["python", "typescript", "TypeScript", "node", ""]),
    "commands": st.dictionaries(st.sampled_from([*COMMANDS, "run"]), st.sampled_from(["x", " y ", "", None]), max_size=4),
})
_names = st.sampled_from(["web", "api", "admin-ui", "Web", "a", "worker", ""])


@given(st.dictionaries(_names, _entry, max_size=5))
def test_r1_whatever_is_accepted_is_well_formed(raw):
    """The components that come back are safe to use as they are, whatever was written beside them."""
    found = parse_components(raw)
    folders = []
    for c in found.items:
        parts = c.path.split("/")
        assert ".." not in parts and "." not in parts and "" not in parts
        assert "\\" not in c.path and not c.path.startswith(("/", "~")) and parts[0].casefold() != ".git"
        assert c.language in LANGUAGES
        assert c.commands.get("test") and set(c.commands) <= set(COMMANDS)
        assert all(v and v == v.strip() for v in c.commands.values())
        folders.append([p.casefold() for p in parts])
    for i, a in enumerate(folders):
        for b in folders[i + 1:]:
            shorter = min(len(a), len(b))
            assert a[:shorter] != b[:shorter]  # no folder is another's, or inside another's


@given(st.dictionaries(_names, _entry, max_size=5))
def test_r1_what_is_accepted_reads_back_as_itself(raw):
    """Writing the accepted components out and reading them again changes nothing: reading is settled."""
    found = parse_components(raw)
    again = parse_components({c.name: {"path": c.path, "language": c.language, "commands": dict(c.commands)}
                              for c in found.items})
    assert again.problems == [] and again.items == found.items


@given(st.dictionaries(_names, _entry, max_size=5))
def test_r1_every_component_written_is_accepted_or_has_a_problem(raw):
    found = parse_components(raw)
    for name in raw:
        assert name in found.names or any(repr(name) in p or f"components.{name}" in p for p in found.problems)
