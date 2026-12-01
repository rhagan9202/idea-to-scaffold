"""The components an item names, for its brief (R15)."""
from __future__ import annotations

from idea_to_scaffold.components import Component, component_checks, named

WEB = Component("web", "apps/web", "typescript", {"test": "pnpm test", "lint": "pnpm lint"})
API = Component("api", "apps/api", "python", {"test": "uv run pytest"})


def test_r15_the_named_components_come_in_declared_order_with_why():
    chosen = named(["api", "web"], [WEB, API])
    assert chosen.names == ["web", "api"] and chosen.everything is None and chosen.declared == ("web", "api")
    assert chosen.reasons == {"web": "the item names it", "api": "the item names it"}


def test_r15_only_the_named_components_are_chosen():
    chosen = named(["api"], [WEB, API])
    assert chosen.names == ["api"] and chosen.declared == ("web", "api") and chosen.reasons == {"api": "the item names it"}
    assert [c.label for c in component_checks(chosen)] == ["api:test"]


def test_r15_a_name_the_package_doesnt_declare_and_no_name_choose_nothing():
    assert named(["db"], [WEB, API]).names == [] and named([], [WEB, API]).names == []
    assert named(["web"], []).names == [] and named(["web"], []).declared == ()
