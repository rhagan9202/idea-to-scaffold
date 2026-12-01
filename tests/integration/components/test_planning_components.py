"""A plan written with components imports and validates, and a brief names the components' commands (R15)."""
from __future__ import annotations

from pathlib import Path

from idea_to_scaffold.cli import main

from ...conftest import EXAMPLE
from ...test_landing import git_identity, repo  # noqa: F401 - fixtures
from ...test_parallel import run_json, set_field
from .test_gate_components import LINT, OK, mono  # noqa: F401 - fixture

COMPONENTS = ('components:\n'
              '  web: {path: apps/web, language: typescript, commands: {test: "pnpm test"}}\n'
              '  api: {path: apps/api, language: python, commands: {test: "uv run pytest"}}\n\n')


def _export(tmp_path: Path, tag) -> Path:
    """The Streak chat export with two components declared and each item tagged as `tag(ident)` says."""
    text = EXAMPLE.read_text(encoding="utf-8").replace("\nartifacts:\n", "\n" + COMPONENTS + "artifacts:\n", 1)
    out, ident = [], ""
    for line in text.splitlines():
        out.append(line)
        if line.startswith("### T-"):
            ident = line.split()[1]
        if line.startswith("- **Status:**") and ident and tag(ident):
            out.append(f"- **Components:** {tag(ident)}")
    path = tmp_path / "export.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def _errors(capsys, dest: Path) -> list[str]:
    code, out = run_json(capsys, "validate", str(dest))
    return [e if isinstance(e, str) else e["message"] for e in out.get("errors", [])]


def test_r15_a_plan_whose_items_name_their_components_imports_and_validates(tmp_path, capsys):
    dest = tmp_path / "plan"
    assert main(["import", str(_export(tmp_path, lambda ident: "api")), "--into", str(dest)]) == 0
    capsys.readouterr()
    assert _errors(capsys, dest) == []
    code, out = run_json(capsys, "validate", str(dest))
    assert code == 0 and out["ok"] is True


def test_r15_importing_a_plan_with_an_untagged_item_names_it_and_fails(tmp_path, capsys):
    dest = tmp_path / "plan"
    export = _export(tmp_path, lambda ident: "" if ident == "T-2.2" else "api")
    capsys.readouterr()
    assert main(["import", str(export), "--into", str(dest)]) == 1
    text = capsys.readouterr().out
    assert "ERROR   T-2.2: has no Components: name the components it belongs to (web, api)\n" in text
    assert "package has 1 error(s)" in text
    assert [e for e in _errors(capsys, dest) if "T-2." in e] == [
        "T-2.2: has no Components: name the components it belongs to (web, api)"]  # the files were still written


def test_r15_importing_a_plan_that_names_an_undeclared_component_fails(tmp_path, capsys):
    dest = tmp_path / "plan"
    export = _export(tmp_path, lambda ident: "db" if ident == "T-2.3" else "web, api")
    capsys.readouterr()
    assert main(["import", str(export), "--into", str(dest)]) == 1
    text = capsys.readouterr().out
    assert ("ERROR   T-2.3: Components names db, which package.yaml doesn't declare (the components are web, api)\n"
            in text) and "package has 1 error(s)" in text


def test_r15_a_brief_names_the_checks_of_the_items_components_and_where_they_run(mono, capsys):  # noqa: F811
    code, out = run_json(capsys, "brief", "T-2.1", str(mono))
    assert code == 0, out
    assert [(c["name"], c.get("folder")) for c in out["checks"]] == [
        ("test", None), ("lint", None), ("web:test", "apps/web"), ("web:lint", "apps/web"),
        ("api:test", "apps/api"), ("api:lint", "apps/api")]
    assert all("folder" not in c for c in out["checks"][:2])
    text = out["brief"]
    assert f"web:test `{OK}` (run in `apps/web/`); web:lint `{LINT}` (run in `apps/web/`); api:test" in text
    assert ("A change in another component runs that component's checks as well, and a change outside every "
            "component runs them all. They are evidence that the requirements are met, not the goal") in text


def test_r15_a_brief_leaves_out_the_components_the_item_doesnt_name(mono, capsys):  # noqa: F811
    set_field(mono, "T-2.1", "Components", "api")
    code, out = run_json(capsys, "brief", "T-2.1", str(mono))
    assert [c["name"] for c in out["checks"]] == ["test", "lint", "api:test", "api:lint"]
    assert "web:test" not in out["brief"] and "A change in another component" in out["brief"]


def test_a_brief_for_a_package_without_components_says_nothing_of_them(repo, capsys):  # noqa: F811
    code, out = run_json(capsys, "brief", "T-2.1", str(repo))
    assert code == 0 and [c["name"] for c in out["checks"]] == ["test", "lint"]
    assert all("folder" not in c for c in out["checks"])
    assert "another component" not in out["brief"] and "(run in" not in out["brief"]
    assert "lint `" in out["brief"] and "`. They are evidence that the requirements are met, not the goal" in out["brief"]


