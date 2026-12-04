"""Which components are set up for the app (R9): the ones its programs run in, when the held-out tests run."""
from __future__ import annotations

from idea_to_scaffold import pipeline
from idea_to_scaffold.checks import Check
from idea_to_scaffold.components import ComponentCheck
from idea_to_scaffold.gate import Policy

COMPONENTS = {"web": {"path": "apps/web", "language": "typescript",
                      "commands": {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test"}},
              "api": {"path": "apps/api", "language": "python", "commands": {"setup": "uv sync", "test": "uv run pytest"}},
              "docs": {"path": "apps/docs", "language": "typescript", "commands": {"setup": "true", "test": "pnpm test"}}}
WEB = {"command": "pnpm exec vite", "folder": "apps/web", "ready": "http://127.0.0.1:5173/"}
API = {"command": "uv run python -m app", "folder": "apps/api", "ready": "http://127.0.0.1:8000/health"}
ACCEPTANCE = Check("acceptance", "pnpm exec playwright test")
TEST = Check("api:test", "uv run pytest", "apps/api")


def _policy(**app: dict) -> Policy:
    return Policy.of({"components": COMPONENTS, "gate": {"app": app}}, "test")


def test_r9_the_component_a_program_runs_in_is_set_up_for_the_held_out_tests():
    assert pipeline.app_setups(_policy(web=WEB), [TEST, ACCEPTANCE]) == [
        ComponentCheck("web", "apps/web", "setup", "pnpm install --frozen-lockfile")]


def test_r9_every_programs_component_is_set_up_in_the_order_the_components_are_declared():
    setups = pipeline.app_setups(_policy(api=API, web=WEB), [ACCEPTANCE])
    assert [(s.component, s.command) for s in setups] == [("web", "pnpm install --frozen-lockfile"), ("api", "uv sync")]


def test_r9_without_the_held_out_check_nothing_is_set_up_for_the_app():
    assert pipeline.app_setups(_policy(web=WEB), [TEST]) == []
    assert pipeline.app_setups(_policy(web=WEB), []) == []


def test_r9_without_an_app_nothing_is_set_up_for_it():
    assert pipeline.app_setups(Policy.of({"components": COMPONENTS}, "test"), [ACCEPTANCE]) == []


def test_r9_a_program_outside_every_component_or_in_one_with_no_setup_adds_none():
    root = {"command": "node server.js", "ready": "http://127.0.0.1:3001/"}
    docs = {"command": "pnpm exec vite", "folder": "apps/docs", "ready": "http://127.0.0.1:5174/"}
    nested = {"command": "pnpm exec vite", "folder": "apps/web/admin", "ready": "http://127.0.0.1:5175/"}
    assert pipeline.app_setups(_policy(root=root, docs=docs, nested=nested), [ACCEPTANCE]) == []
