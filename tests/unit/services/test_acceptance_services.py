"""`gate.services.acceptance` (R19): the services only the held-out tests use, which a run without those tests
doesn't start. What package.yaml may say, and which services a run starts."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.services import Migrate, Services, parse_acceptance, parse_services

BOTH = Services("compose.yaml", ("db", "browser"), None, ("browser",))


# --- what package.yaml asks for -------------------------------------------------------------------------------------

def test_r19_without_the_setting_no_service_is_for_the_held_out_tests_alone():
    assert parse_services({"start": ["db", "browser"]}) == (Services("compose.yaml", ("db", "browser")), [])
    assert Services("compose.yaml", ("db",)).acceptance == ()
    assert parse_acceptance(None, ["db"]) == ((), [])


def test_r19_the_setting_names_services_of_start_in_the_order_written():
    assert parse_services({"start": ["db", "browser"], "acceptance": ["browser"]}) == (BOTH, [])
    assert parse_acceptance(["browser", "db"], ["db", "browser"]) == (("browser", "db"), [])
    assert parse_acceptance([], ["db"]) == ((), [])


def test_r19_the_setting_is_kept_beside_migrate():
    asked = {"start": ["db", "browser"], "acceptance": ["browser"], "migrate": "alembic upgrade head"}
    assert parse_services(asked) == (
        Services("compose.yaml", ("db", "browser"), Migrate("alembic upgrade head"), ("browser",)), [])


@pytest.mark.parametrize(("written", "problems"), [
    ("browser", ["gate.services.acceptance must be a list of service names, not str"]),
    ({"browser": True}, ["gate.services.acceptance must be a list of service names, not dict"]),
    (True, ["gate.services.acceptance must be a list of service names, not bool"]),
    (["cache"], ["gate.services.acceptance: 'cache' isn't one of gate.services.start"]),
    ([3], ["gate.services.acceptance: 3 isn't one of gate.services.start"]),
    ([["browser"]], ["gate.services.acceptance: ['browser'] isn't one of gate.services.start"]),
    (["browser", "browser"], ["gate.services.acceptance names browser twice"]),
    (["browser", "cache", "browser", None], [
        "gate.services.acceptance: 'cache' isn't one of gate.services.start",
        "gate.services.acceptance names browser twice",
        "gate.services.acceptance: None isn't one of gate.services.start"]),
])
def test_r19_a_setting_that_isnt_well_formed_names_each_problem_and_marks_nothing(written, problems):
    assert parse_acceptance(written, ["db", "browser"]) == ((), problems)


def test_r19_services_with_a_bad_setting_start_nothing_as_any_bad_services_do():
    assert parse_services({"start": ["db"], "acceptance": ["browser"]}) == (
        None, ["gate.services.acceptance: 'browser' isn't one of gate.services.start"])


def test_r19_a_name_start_refused_isnt_one_of_start():
    services, problems = parse_services({"start": ["DB"], "acceptance": ["DB"]})
    assert services is None
    assert problems == ["gate.services.start: 'DB' isn't a service name (letters, digits, - and _)",
                        "gate.services.acceptance: 'DB' isn't one of gate.services.start"]


# --- which services a run starts ------------------------------------------------------------------------------------

def test_r19_a_run_with_held_out_tests_starts_every_service():
    assert BOTH.for_run(True) is BOTH


def test_r19_a_run_without_them_leaves_out_the_ones_only_they_use():
    assert BOTH.for_run(False) == Services("compose.yaml", ("db",), None, ("browser",))


def test_r19_the_other_settings_and_the_order_of_start_are_kept():
    asked = Services("deploy/compose.yaml", ("cache", "browser", "db"), Migrate("m", "apps/api"), ("browser",))
    assert asked.for_run(False) == Services("deploy/compose.yaml", ("cache", "db"), Migrate("m", "apps/api"),
                                            ("browser",))


def test_r19_without_the_setting_every_run_starts_every_service():
    plain = Services("compose.yaml", ("db", "browser"))
    assert plain.for_run(False) is plain and plain.for_run(True) is plain


def test_r19_when_only_the_held_out_tests_use_any_service_a_run_without_them_starts_none():
    only = Services("compose.yaml", ("browser",), None, ("browser",))
    assert only.for_run(False) is None
    assert only.for_run(True) is only


NAMES = st.lists(st.sampled_from(["db", "browser", "cache", "queue", "mail"]), unique=True, min_size=1)


@given(start=NAMES, data=st.data())
def test_r19_a_run_without_held_out_tests_starts_exactly_the_rest_in_order(start, data):
    only = tuple(data.draw(st.lists(st.sampled_from(start), unique=True)))
    asked = Services("compose.yaml", tuple(start), None, only)
    rest = tuple(name for name in start if name not in only)
    got = asked.for_run(False)
    assert (got.start if got is not None else ()) == rest
    assert asked.for_run(True) is asked
    if got is not None:
        assert got.acceptance == only and got.compose == asked.compose


@given(start=NAMES, data=st.data())
def test_r19_parsing_accepts_every_subset_of_start_and_keeps_it(start, data):
    only = data.draw(st.lists(st.sampled_from(start), unique=True))
    services, problems = parse_services({"start": start, "acceptance": only})
    assert problems == [] and services is not None and services.acceptance == tuple(only)
