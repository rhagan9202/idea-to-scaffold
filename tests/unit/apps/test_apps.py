"""`gate.app`: the programs the gate starts for the held-out tests, as package.yaml writes them (R9)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.apps import (
    HOSTS,
    MAX_WAIT,
    SETTINGS,
    WAIT,
    Program,
    parse_app,
    parse_program,
    ready_problem,
    wait_problem,
)

API = {"command": "uv run python -m app", "folder": "apps/api", "ready": "http://127.0.0.1:8000/health"}
WEB = {"command": " pnpm exec vite ", "ready": " http://localhost:5173/ ", "wait": 120}


def test_r9_no_setting_asks_for_no_program():
    assert parse_app(None) == ((), [])


def test_r9_each_program_has_a_command_a_folder_and_an_address_that_answers():
    programs, problems = parse_app({"api": API, "web": WEB})
    assert problems == []
    assert programs == (Program("api", "uv run python -m app", "http://127.0.0.1:8000/health", "apps/api", 60.0),
                        Program("web", "pnpm exec vite", "http://localhost:5173/", "", 120.0))


def test_r9_the_programs_keep_the_order_they_are_written_in():
    assert [p.name for p in parse_app({"web": WEB, "api": API})[0]] == ["web", "api"]


def test_r9_the_numbers_a_program_waits_with():
    assert (WAIT, MAX_WAIT) == (60.0, 600.0) and Program("a", "b", "c").wait == 60.0 and Program("a", "b", "c").folder == ""
    assert SETTINGS == ("command", "folder", "ready", "wait") and HOSTS == ("127.0.0.1", "localhost")


def test_r9_a_folder_is_written_as_a_components_path_is():
    assert parse_app({"api": {**API, "folder": "./apps//api/"}})[0][0].folder == "apps/api"
    assert parse_app({"api": {**API, "folder": ""}})[0][0].folder == ""
    assert parse_app({"api": {**API, "folder": None}})[0][0].folder == ""


@pytest.mark.parametrize("written, problem", [
    ([], "gate.app must be a mapping of programs (name: {command, folder, ready, wait}), not list"),
    ("api", "gate.app must be a mapping of programs (name: {command, folder, ready, wait}), not str"),
    ({"api": "uv run"}, "gate.app.api must be a mapping (command, folder, ready, wait), not str"),
    ({"api": None}, "gate.app.api must be a mapping (command, folder, ready, wait), not NoneType"),
    ({"API": API}, "gate.app: 'API' isn't a program's name (letters, digits, - and _)"),
    ({"-api": API}, "gate.app: '-api' isn't a program's name (letters, digits, - and _)"),
    ({"a b": API}, "gate.app: 'a b' isn't a program's name (letters, digits, - and _)"),
    ({"api\n": API}, "gate.app: 'api\\n' isn't a program's name (letters, digits, - and _)"),
    ({1: API}, "gate.app: 1 isn't a program's name (letters, digits, - and _)"),
    ({"api": {**API, "port": 8000}}, "gate.app.api.port isn't a setting (command, folder, ready, wait)"),
    ({"api": {**API, "command": ""}}, "gate.app.api.command is required: what starts the program"),
    ({"api": {**API, "command": "  "}}, "gate.app.api.command is required: what starts the program"),
    ({"api": {**API, "command": ["uv", "run"]}}, "gate.app.api.command is required: what starts the program"),
    ({"api": {"ready": API["ready"]}}, "gate.app.api.command is required: what starts the program"),
    ({"api": {**API, "folder": "../api"}}, "gate.app.api.folder '../api' can't leave the repository (..)"),
    ({"api": {**API, "folder": "/srv/api"}}, "gate.app.api.folder '/srv/api' must be relative to the repository root"),
    ({"api": {**API, "folder": 3}}, "gate.app.api.folder must be text, not int"),
    ({"api": {**API, "wait": "60"}}, "gate.app.api.wait must be a number of seconds, not str"),
    ({"api": {**API, "wait": True}}, "gate.app.api.wait must be a number of seconds, not bool"),
    ({"api": {**API, "wait": None}}, "gate.app.api.wait must be a number of seconds, not NoneType"),
    ({"api": {**API, "wait": 0}}, "gate.app.api.wait must be from 1 to 600 seconds, not 0"),
    ({"api": {**API, "wait": 0.5}}, "gate.app.api.wait must be from 1 to 600 seconds, not 0.5"),
    ({"api": {**API, "wait": 601}}, "gate.app.api.wait must be from 1 to 600 seconds, not 601"),
])
def test_r9_a_setting_that_is_not_well_formed_starts_nothing_and_says_why(written, problem):
    assert parse_app(written) == ((), [problem])


def test_r9_the_longest_and_shortest_waits_are_allowed():
    assert parse_app({"api": {**API, "wait": 1}})[0][0].wait == 1.0
    assert parse_app({"api": {**API, "wait": 600}})[0][0].wait == 600.0
    assert parse_app({"api": {**API, "wait": 2.5}})[0][0].wait == 2.5
    assert wait_problem(1) is None and wait_problem(600.0) is None


def test_r9_one_bad_program_starts_none_and_every_problem_is_listed():
    programs, problems = parse_app({"web": WEB, "api": {"command": "", "ready": "ftp://x", "wait": 0, "x": 1}})
    assert programs == ()
    assert problems == ["gate.app.api.x isn't a setting (command, folder, ready, wait)",
                        "gate.app.api.command is required: what starts the program",
                        "gate.app.api.ready 'ftp://x' must start with http://",
                        "gate.app.api.wait must be from 1 to 600 seconds, not 0"]


def test_r9_a_program_alone_is_parsed_the_same_way():
    assert parse_program("api", API) == (Program("api", API["command"], API["ready"], "apps/api"), [])
    assert parse_program("api", {})[0] is None


REQUIRED = "is required: the address that answers once the program is ready, such as http://127.0.0.1:8000/health"


@pytest.mark.parametrize("value, problem", [
    (None, REQUIRED),
    ("", REQUIRED),
    ("   ", REQUIRED),
    (8000, REQUIRED),
    ("https://127.0.0.1:8000/", "'https://127.0.0.1:8000/' must start with http://"),
    ("127.0.0.1:8000/health", "'127.0.0.1:8000/health' must start with http://"),
    ("http://example.com:8000/", "'http://example.com:8000/' must be on this machine (127.0.0.1 or localhost): "
                                  "the program runs in the check's sandbox"),
    ("http://0.0.0.0:8000/", "'http://0.0.0.0:8000/' must be on this machine (127.0.0.1 or localhost): "
                              "the program runs in the check's sandbox"),
    ("http://:8000/", "'http://:8000/' must be on this machine (127.0.0.1 or localhost): "
                      "the program runs in the check's sandbox"),
    ("http://127.0.0.1/health", "'http://127.0.0.1/health' must name the port"),
    ("http://localhost", "'http://localhost' must name the port"),
    ("http://127.0.0.1:port/", "'http://127.0.0.1:port/' isn't an address"),
    ("http://127.0.0.1:99999/", "'http://127.0.0.1:99999/' isn't an address"),
    ("http://[::1/", "'http://[::1/' isn't an address"),
    ("http://me@127.0.0.1:8000/", "'http://me@127.0.0.1:8000/' mustn't hold a user name or a password"),
    ("http://me:pw@localhost:8000/", "'http://me:pw@localhost:8000/' mustn't hold a user name or a password"),
])
def test_r9_an_address_that_cant_be_asked_says_why(value, problem):
    assert ready_problem(value) == problem
    assert parse_app({"api": {**API, "ready": value}}) == ((), [f"gate.app.api.ready {problem}"])


@pytest.mark.parametrize("value", ["http://127.0.0.1:8000/health", "http://localhost:5173", "http://LOCALHOST:1/",
                                   " http://127.0.0.1:65535/a?b=c "])
def test_r9_an_address_on_this_machine_with_a_port_is_fine(value):
    assert ready_problem(value) is None


names = st.from_regex(r"[a-z0-9][a-z0-9_-]{0,8}", fullmatch=True)
entries = st.fixed_dictionaries({
    "command": st.text(min_size=1, max_size=20).filter(lambda s: s.strip()),
    "ready": st.builds(lambda host, port, path: f"http://{host}:{port}/{path}", st.sampled_from(HOSTS),
                       st.integers(1, 65535), st.from_regex(r"[a-z]{0,6}", fullmatch=True)),
}, optional={"wait": st.one_of(st.integers(1, 600), st.floats(1, 600)),
             "folder": st.from_regex(r"[a-z]{1,5}(/[a-z]{1,5}){0,2}", fullmatch=True)})


@given(st.dictionaries(names, entries, max_size=4))
def test_r9_property_well_formed_programs_come_back_as_written(written):
    programs, problems = parse_app(written)
    assert problems == [] and [p.name for p in programs] == list(written)
    for program in programs:
        entry = written[program.name]
        assert program.command == entry["command"].strip() and program.ready == entry["ready"]
        assert program.wait == float(entry.get("wait", 60)) and program.folder == entry.get("folder", "")


anything = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=12),
                        lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=6), inner, max_size=4),
                        max_leaves=12)


@given(anything)
def test_r9_property_anything_else_is_programs_or_problems_never_both_and_never_an_error(written):
    programs, problems = parse_app(written)
    assert not (programs and problems)
    assert all(isinstance(p, Program) for p in programs) and all(p.startswith("gate.app") for p in problems)
    if written is not None and not programs:
        assert problems or written == {}


def test_r9_a_program_once_read_cant_be_changed():
    import dataclasses
    program = Program("web", "vite", "http://127.0.0.1:5173/")
    with pytest.raises(dataclasses.FrozenInstanceError):
        program.command = "rm -rf ."  # type: ignore[misc]
