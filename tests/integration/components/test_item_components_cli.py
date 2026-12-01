"""Backlog items name their components, and `its validate` holds them to it (R3)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from idea_to_scaffold.backlog import load_backlog
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import Package
from idea_to_scaffold.validate import validate

COMPONENTS = """
components:
  web: {path: apps/web, language: typescript, commands: {test: "pnpm test"}}
  api: {path: apps/api, language: python, commands: {test: "uv run pytest"}}
"""


def _declare(plan: Path, text: str = COMPONENTS) -> Path:
    manifest = plan / "package.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + text, encoding="utf-8")
    return plan


def _tag(plan: Path, names: dict[str, str]) -> None:
    """Give each item in `names` a Components line, under its Status line."""
    backlog = plan / "planning/07-backlog.md"
    out, current = [], None
    for line in backlog.read_text(encoding="utf-8").splitlines():
        heading = re.match(r"###\s+(T-\d+\.\d+)", line)
        current = heading.group(1) if heading else current
        out.append(line)
        if "**Status:**" in line and current in names:
            out.append(f"- **Components:** {names[current]}")
    backlog.write_text("\n".join(out) + "\n", encoding="utf-8")


def _open(plan: Path) -> list[str]:
    return [i.id for i in load_backlog(Package.load(plan)) if i.status in ("todo", "in-progress", "blocked")]


def _validate(capsys, plan: Path, *argv: str) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["validate", str(plan), *argv])
    return code, capsys.readouterr().out


def test_r3_a_package_without_components_asks_its_items_for_none(plan):
    assert validate(Package.load(plan)).errors == []
    assert all(item.components == [] for item in load_backlog(Package.load(plan)))


def test_r3_validate_fails_on_an_open_item_that_names_no_component(plan, capsys):
    ids = _open(_declare(plan))
    assert len(ids) >= 2
    code, out = _validate(capsys, plan, "--json")
    assert code == 1
    assert json.loads(out)["errors"] == [f"{i}: has no Components: name the components it belongs to (web, api)"
                                         for i in ids]
    code, out = _validate(capsys, plan)
    assert code == 1 and f"ERROR   {ids[0]}: has no Components: name the components it belongs to (web, api)\n" in out


def test_r3_validate_passes_once_every_open_item_names_its_components(plan, capsys):
    ids = _open(_declare(plan))
    _tag(plan, {i: ("web, api" if n == 0 else "`api`") for n, i in enumerate(ids)})
    code, out = _validate(capsys, plan, "--json")
    assert code == 0 and json.loads(out)["errors"] == []
    items = {i.id: i for i in load_backlog(Package.load(plan))}
    assert items[ids[0]].components == ["web", "api"] and items[ids[1]].components == ["api"]


def test_r3_validate_fails_on_a_component_package_yaml_does_not_declare(plan, capsys):
    ids = _open(_declare(plan))
    _tag(plan, {i: "web" for i in ids} | {ids[0]: "web, database"})
    code, out = _validate(capsys, plan, "--json")
    assert code == 1 and json.loads(out)["errors"] == [
        f"{ids[0]}: Components names database, which package.yaml doesn't declare (the components are web, api)"]


def test_r3_validate_fails_on_components_named_in_a_package_that_declares_none(plan, capsys):
    ids = _open(plan)
    _tag(plan, {ids[0]: "web"})
    code, out = _validate(capsys, plan, "--json")
    assert code == 1 and json.loads(out)["errors"] == [
        f"{ids[0]}: Components names web, but package.yaml declares no components"]


def test_r3_show_gives_an_items_components(plan, capsys):
    ids = _open(_declare(plan))
    _tag(plan, {i: "api, web" for i in ids})
    capsys.readouterr()
    assert main(["show", ids[0], str(plan), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["item"]["components"] == ["api", "web"]
