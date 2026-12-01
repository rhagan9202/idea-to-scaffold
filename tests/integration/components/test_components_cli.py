"""Components through real YAML, a real package and `its validate` (R1)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from idea_to_scaffold.cli import main
from idea_to_scaffold.components import Component
from idea_to_scaffold.package import Package
from idea_to_scaffold.validate import validate

GOOD = """
components:
  web:
    path: apps/web/
    language: TypeScript
    commands:
      setup: "pnpm install --frozen-lockfile"
      test: "pnpm test"
      lint: "pnpm lint"
      typecheck: "pnpm tsc --noEmit"
      acceptance: "pnpm playwright test"
  api:
    path: ./apps/api
    language: python
    commands: {test: "uv run pytest", lint: "uv run ruff check .", typecheck: ""}
"""


def _declare(plan: Path, text: str) -> Path:
    manifest = plan / "package.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + text, encoding="utf-8")
    return plan


def _validate(capsys, plan: Path, *argv: str) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["validate", str(plan), *argv])
    return code, capsys.readouterr().out


def test_r1_a_package_without_components_has_none(plan):
    found = Package.load(plan).components
    assert (found.items, found.problems) == ([], [])


def test_r1_package_yaml_declares_components(plan):
    before = validate(Package.load(plan))
    found = Package.load(_declare(plan, GOOD)).components
    assert found.problems == []
    assert found.items == [
        Component("web", "apps/web", "typescript", {
            "setup": "pnpm install --frozen-lockfile", "test": "pnpm test", "lint": "pnpm lint",
            "typecheck": "pnpm tsc --noEmit", "acceptance": "pnpm playwright test"}),
        Component("api", "apps/api", "python", {"test": "uv run pytest", "lint": "uv run ruff check ."}),
    ]
    after = validate(Package.load(plan))
    # Declaring them is no error in itself: the only new ones are what R3 asks of the open items.
    assert before.errors == [] and all("has no Components" in e for e in after.errors)


BAD = """
components:
  web:
    path: /srv/web
    language: node
    commands: {lint: "pnpm lint"}
  API:
    path: apps/api
"""
BAD_ERRORS = [
    "package.yaml: components.web.path '/srv/web' must be relative to the repository root",
    "package.yaml: components.web.language 'node' must be python or typescript",
    "package.yaml: components.web.commands.test is required",
    "package.yaml: components: the name 'API' must be lowercase letters, digits and hyphens, starting with a letter "
    "(web, api, admin-ui)",
]


def test_r1_validate_fails_on_components_that_are_not_well_formed(plan, capsys):
    code, out = _validate(capsys, _declare(plan, BAD), "--json")
    payload = json.loads(out)
    assert code == 1 and payload["valid"] is False and payload["ok"] is False
    assert payload["errors"][:4] == BAD_ERRORS and payload["error"]["code"] == "invalid"
    assert not any("package.yaml" in e for e in payload["errors"][4:])
    code, out = _validate(capsys, plan)
    assert code == 1
    for error in BAD_ERRORS:
        assert f"ERROR   {error}\n" in out
    assert f"package has {len(payload['errors'])} error(s)" in out


@pytest.mark.parametrize("text, error", [
    ("\ncomponents: [web, api]\n",
     "package.yaml: components must be a mapping of name: {path, language, commands}, not list"),
    ("\ncomponents:\n  web: apps/web\n",
     "package.yaml: components.web must be a mapping with path, language and commands, not str"),
    ("\ncomponents:\n  web: {path: 12, language: python, commands: {test: pytest}}\n",
     "package.yaml: components.web.path must be text, not int"),
    ("\ncomponents:\n  web: {path: web, language: python, commands: {test: yes}}\n",  # YAML reads `yes` as true
     "package.yaml: components.web.commands.test must be text, not bool"),
    ("\ncomponents:\n  web: {path: apps, language: python, commands: {test: pytest}}\n"
     "  api: {path: apps/api, language: python, commands: {test: pytest}}\n",
     "package.yaml: components.api.path apps/api is inside components.web (apps)"),
])
def test_r1_what_yaml_reads_is_checked_as_it_was_read(plan, text, error):
    report = validate(Package.load(_declare(plan, text)))
    assert [e for e in report.errors if e.startswith("package.yaml")] == [error] and not report.valid


def test_r1_an_empty_components_key_is_a_package_without_components(plan):
    package = Package.load(_declare(plan, "\ncomponents:\n"))
    assert package.components.items == [] and validate(package).errors == []
