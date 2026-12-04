"""`gate.app` in a scaffold with components (R9): the web app, started by the gate for the held-out tests."""
from __future__ import annotations

import yaml

from idea_to_scaffold.apps import Program, parse_app
from idea_to_scaffold.components import Component
from idea_to_scaffold.gate import Policy
from idea_to_scaffold.package import Package
from idea_to_scaffold.scaffold import APP_NOTE, E2E_BLOCK, SERVICES_BLOCK, WEB_PORT, app_block, scaffold
from idea_to_scaffold.validate import validate

from .test_fullstack_end_to_end import fullstack_plan  # noqa: F401 - fixture
from .test_fullstack_scaffold import API, WEB, _components

VITE = "pnpm exec vite --host 127.0.0.1 --port 5173 --strictPort"
REACT = Component("web", "apps/web", "typescript", {"test": "pnpm test"}, "react")
PYTHON = Component("api", "apps/api", "python", {"test": "uv run pytest"})


# --- the block -----------------------------------------------------------------------------------------------------

def test_r9_the_block_starts_the_react_component_with_vite_on_this_machine_only():
    block = app_block([REACT, PYTHON])
    assert block.startswith(APP_NOTE) and WEB_PORT == 5173
    programs, problems = parse_app(yaml.safe_load("gate:\n" + block)["gate"]["app"])
    assert problems == [] and programs == (Program("web", VITE, "http://127.0.0.1:5173/", "apps/web", 60.0),)
    assert "--strictPort" in VITE  # a port that is taken fails the start; it never moves to one the tests don't ask


def test_r9_the_block_is_written_where_the_components_are():
    block = app_block([Component("site", "clients/site", "typescript", {"test": "x"}, "react"),
                       Component("svc", "services/svc", "python", {"test": "x"})])
    assert f'    web: {{command: "{VITE}", folder: clients/site, ready: "http://127.0.0.1:5173/"}}\n' in block
    assert ('    # api: {command: "uv run python -m app", folder: services/svc, ready: "http://127.0.0.1:8000/health"}\n'
            in block)


def test_r9_the_api_line_is_a_comment_that_the_gate_accepts_once_it_is_not():
    block = app_block([REACT, PYTHON])
    assert yaml.safe_load("gate:\n" + block)["gate"]["app"].keys() == {"web"}
    programs, problems = parse_app(yaml.safe_load("gate:\n" + block.replace("    # api:", "    api:"))["gate"]["app"])
    assert problems == [] and [p.name for p in programs] == ["api", "web"]  # the api starts first
    assert programs[0] == Program("api", "uv run python -m app", "http://127.0.0.1:8000/health", "apps/api", 60.0)


def test_r9_without_a_react_component_the_whole_block_is_a_comment():
    for components in ([PYTHON], [Component("lib", "packages/lib", "typescript", {"test": "x"})], []):
        block = app_block(components)
        assert block.startswith(APP_NOTE) and "  # app:\n    # api: " in block
        assert all(line.lstrip().startswith("#") for line in block.splitlines())
        assert yaml.safe_load("gate:\n  sandbox: auto\n" + block)["gate"] == {"sandbox": "auto"}
    assert "folder: apps/api," in app_block([])


def test_r9_the_first_react_component_is_the_one_started():
    block = app_block([PYTHON, REACT, Component("admin", "apps/admin", "typescript", {"test": "x"}, "react")])
    assert "folder: apps/web," in block and "apps/admin" not in block


def test_r9_the_note_says_what_the_setting_does():
    assert "stops afterwards (gate.app)" in APP_NOTE and "e2e/playwright.config.ts" in APP_NOTE
    assert all(line.startswith("  # ") for line in APP_NOTE.splitlines())


# --- in a scaffold -------------------------------------------------------------------------------------------------

def test_r9_a_fullstack_scaffolds_gate_starts_the_web_app_and_the_browser(fullstack_plan, tmp_path):  # noqa: F811
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    pkg = Package.load(root)
    policy = Policy.of(pkg.manifest, "test")
    assert policy.app == (Program("web", VITE, "http://127.0.0.1:5173/", "apps/web", 60.0),)
    assert policy.services.start == ("db", "browser")
    text = (root / "docs/planning/package.yaml").read_text(encoding="utf-8")
    assert text.endswith(E2E_BLOCK + SERVICES_BLOCK + app_block(pkg.components.items))
    assert text.count("\n  app:\n") == 1
    assert not validate(pkg).errors


def test_r9_the_scaffolded_web_app_has_what_the_command_starts(fullstack_plan, tmp_path):  # noqa: F811
    import json
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    package = json.loads((root / "apps/web/package.json").read_text(encoding="utf-8"))
    assert "vite" in package["devDependencies"] and (root / "apps/web/index.html").is_file()
    assert 'baseURL: "http://127.0.0.1:5173"' in (root / "e2e/playwright.config.ts").read_text(encoding="utf-8")


def test_r9_a_scaffold_of_python_components_starts_no_app(plan, tmp_path):
    root = scaffold(_components(plan, API, names="api"), tmp_path / "out", git=False).path
    pkg = Package.load(root)
    assert Policy.of(pkg.manifest, "test").app == () and not validate(pkg).errors
    assert "  # app:\n" in (root / "docs/planning/package.yaml").read_text(encoding="utf-8")


def test_r9_a_scaffold_of_one_stack_says_nothing_of_an_app(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    text = (root / "docs/planning/package.yaml").read_text(encoding="utf-8")
    assert "gate.app" not in text and "app:" not in text
    assert Policy.of(Package.load(root).manifest, "test").app == ()


def test_r9_a_plan_that_sets_its_own_gate_keeps_it(plan, tmp_path):
    manifest = _components(plan, WEB, API) / "package.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\ngate:\n  timeout: 60\n", encoding="utf-8")
    root = scaffold(plan, tmp_path / "out", git=False).path
    assert Policy.of(Package.load(root).manifest, "test").app == ()
