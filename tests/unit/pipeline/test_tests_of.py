"""Which check tests a file of a package with components (R4)."""
from __future__ import annotations

from types import SimpleNamespace

from idea_to_scaffold.checks import Check
from idea_to_scaffold.components import Component
from idea_to_scaffold.pipeline import _tests_of

WEB = Component("web", "apps/web", "typescript", {"test": "pnpm test"})
API = Component("api", "apps/api", "python", {"test": "true"})


def _policy(test=None):
    return SimpleNamespace(components=[WEB, API], commands={} if test is None else {"test": test})


def test_r4_a_components_file_is_tested_by_its_test_command_in_its_folder():
    assert _tests_of(_policy("make test"))("apps/web/src/a.ts") == Check("web:test", "pnpm test", "apps/web")


def test_r4_a_file_outside_the_components_is_tested_by_the_top_level_command_from_the_root():
    assert _tests_of(_policy("make test"))("tools/a.py") == Check("test", "make test", "")


def test_r4_a_file_no_command_tests_has_no_check():
    assert _tests_of(_policy("make test"))("apps/api/a.py") is None  # api's test is `true`
    assert _tests_of(_policy())("tools/a.py") is None
    assert _tests_of(_policy("true"))("tools/a.py") is None
