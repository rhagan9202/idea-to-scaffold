"""`gate.services.migrate` (R13): the command that brings a gate run's empty database to the schema."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold import gate, pipeline
from idea_to_scaffold.checks import Check
from idea_to_scaffold.services import Migrate, Services, parse_migrate, parse_services


def test_r13_migrate_is_a_command_or_a_command_with_the_folder_it_runs_in():
    assert parse_migrate("uv run alembic upgrade head") == (Migrate("uv run alembic upgrade head", ""), [])
    assert parse_migrate({"command": " uv run alembic upgrade head ", "folder": "apps/api/"}) == (
        Migrate("uv run alembic upgrade head", "apps/api"), [])
    assert parse_migrate({"command": "make migrate"}) == (Migrate("make migrate"), [])
    assert parse_migrate({"command": "make migrate", "folder": None}) == (Migrate("make migrate"), [])
    assert parse_migrate(None) == (None, [])


@pytest.mark.parametrize(("written", "problem"), [
    (5, "gate.services.migrate must be a command, or a mapping (command, folder), not int"),
    (["alembic"], "gate.services.migrate must be a command, or a mapping (command, folder), not list"),
    (True, "gate.services.migrate must be a command, or a mapping (command, folder), not bool"),
    ("", "gate.services.migrate.command is required: the command that migrates the database"),
    ("   ", "gate.services.migrate.command is required: the command that migrates the database"),
    ({}, "gate.services.migrate.command is required: the command that migrates the database"),
    ({"command": 5}, "gate.services.migrate.command is required: the command that migrates the database"),
    ({"folder": "apps/api"}, "gate.services.migrate.command is required: the command that migrates the database"),
    ({"command": "a\nb"}, "gate.services.migrate.command must be one line"),
    ({"command": "a\rb"}, "gate.services.migrate.command must be one line"),
    ({"command": "x", "in": "apps/api"}, "gate.services.migrate.in isn't a setting (command, folder)"),
    ({"command": "x", "folder": "/abs"}, "gate.services.migrate.folder '/abs' must be relative to the repository root"),
    ({"command": "x", "folder": 7}, "gate.services.migrate.folder must be text, not int"),
    ({"command": "x", "folder": "apps/*"}, "gate.services.migrate.folder 'apps/*' must be one folder, not a pattern"),
])
def test_r13_a_migrate_setting_that_isnt_well_formed_is_a_problem_and_migrates_nothing(written, problem):
    assert parse_migrate(written) == (None, [problem])


def test_r13_every_problem_of_a_migrate_setting_is_reported_at_once():
    found, problems = parse_migrate({"command": "", "folder": "..", "extra": 1})
    assert found is None and len(problems) == 3
    assert problems[0] == "gate.services.migrate.extra isn't a setting (command, folder)"
    assert problems[1].startswith("gate.services.migrate.command is required")
    assert problems[2].startswith("gate.services.migrate.folder")


def test_r13_services_carry_the_migration_and_a_malformed_one_starts_nothing():
    assert parse_services({"start": ["db"], "migrate": "make migrate"}) == (
        Services("compose.yaml", ("db",), Migrate("make migrate")), [])
    assert parse_services({"start": ["db"]}) == (Services("compose.yaml", ("db",), None), [])
    assert parse_services({"start": ["db"], "migrate": 5}) == (
        None, ["gate.services.migrate must be a command, or a mapping (command, folder), not int"])
    assert parse_services({"start": [], "migrate": 5})[1] == [
        "gate.services.start is required: the compose services a gate run starts",
        "gate.services.migrate must be a command, or a mapping (command, folder), not int"]


@given(st.recursive(st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=12)),
                    lambda inner: st.one_of(st.lists(inner, max_size=3),
                                            st.dictionaries(st.sampled_from(["command", "folder", "x"]), inner,
                                                            max_size=3)), max_leaves=10))
def test_r13_reading_migrate_never_raises_and_gives_a_migration_or_problems(written):
    found, problems = parse_migrate(written)
    assert (found is None) or (not problems and found.command.strip() == found.command and found.command
                               and "\n" not in found.command and not found.folder.startswith(("/", "..")))
    assert found is not None or problems or written is None


def test_r13_the_migration_is_frozen():
    import dataclasses
    with pytest.raises(dataclasses.FrozenInstanceError):
        Migrate("x").command = "y"  # type: ignore[misc]


# --- the check the gate runs ------------------------------------------------------------------------------------------

def _policy(migrate: object) -> gate.Policy:
    return gate.Policy.of({"gate": {"services": {"start": ["db"], **({"migrate": migrate} if migrate else {})}}}, "main")


def test_r13_the_gate_migrates_with_a_check_named_migrate_in_the_folder_written():
    assert pipeline.migrate_check(_policy({"command": "make migrate", "folder": "apps/api"}), []) == Check(
        "migrate", "make migrate", "apps/api")
    assert pipeline.migrate_check(_policy("make migrate"), [object()]) == Check("migrate", "make migrate", "")


def test_r13_nothing_migrates_without_the_setting_without_services_or_when_no_container_started():
    assert pipeline.migrate_check(_policy(None), []) is None
    assert pipeline.migrate_check(gate.Policy(), []) is None
    assert pipeline.migrate_check(_policy("make migrate"), None) is None
