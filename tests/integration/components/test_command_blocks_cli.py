"""A scaffold with components carries every component's commands in CI, AGENTS.md and HANDOFF.md, and `its link`
keeps them in step with package.yaml (R2)."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from idea_to_scaffold import blocks
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import Package
from idea_to_scaffold.scaffold import scaffold

from ..stacks.test_fullstack_scaffold import API, WEB, _components

CI = ".github/workflows/ci.yml"
FILES = sorted(["AGENTS.md", "HANDOFF.md", CI])


def run_json(capsys, *argv: str) -> tuple[int, dict]:
    capsys.readouterr()
    code = main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def _repo(plan: Path, tmp_path: Path, *entries: str, names: str = "web, api") -> Path:
    return scaffold(_components(plan, *entries, names=names), tmp_path / "out", git=False).path


def _steps(root: Path) -> list[dict]:
    return yaml.safe_load((root / CI).read_text())["jobs"]["test"]["steps"]


def _block(root: Path, rel: str) -> list[str]:
    text = (root / rel).read_text()
    return text.split(blocks.MD_START + "\n")[1].split("\n" + blocks.MD_END)[0].split("\n")


def test_r2_a_scaffolds_ci_runs_every_components_commands_in_its_folder(plan, tmp_path, capsys):
    root = _repo(plan, tmp_path, WEB, API)
    mine = [step for step in _steps(root) if "working-directory" in step]
    assert mine == [
        {"name": "web: setup", "run": "pnpm install --frozen-lockfile", "working-directory": "apps/web"},
        {"name": "web: lint", "run": "pnpm lint", "working-directory": "apps/web"},
        {"name": "web: typecheck", "run": "pnpm typecheck", "working-directory": "apps/web"},
        {"name": "web: test", "run": "pnpm test", "working-directory": "apps/web"},
        {"name": "api: setup", "run": "uv sync", "working-directory": "apps/api"},
        {"name": "api: lint", "run": "uv run ruff check .", "working-directory": "apps/api"},
        {"name": "api: test", "run": "uv run pytest", "working-directory": "apps/api"},
    ]
    code, out = run_json(capsys, "link", "--check", str(root))
    assert code == 0 and out["changed"] == []


def test_r2_the_steps_sit_between_the_markers_after_the_toolchains(plan, tmp_path):
    root = _repo(plan, tmp_path, WEB, API)
    ci = (root / CI).read_text()
    block = ci.split("      # its:commands")[1].split("      # /its:commands")[0]
    assert '      - name: "web: setup"\n        run: pnpm install --frozen-lockfile\n' \
           '        working-directory: "apps/web"\n' in block
    assert ci.index("astral-sh/setup-uv") < ci.index("# its:commands") < ci.index("# /its:commands") < ci.index("  plan:")
    assert "${" not in ci


def test_r2_a_scaffold_tells_agents_each_components_commands(plan, tmp_path):
    root = _repo(plan, tmp_path, WEB, API)
    top = blocks.command_lines(Package.load(root))
    wanted = [
        "- **web** (`apps/web`, typescript, react), from that folder:",
        "  - **Setup:** `pnpm install --frozen-lockfile`",
        "  - **Test:** `pnpm test`",
        "  - **Lint:** `pnpm lint`",
        "  - **Typecheck:** `pnpm typecheck`",
        "- **api** (`apps/api`, python), from that folder:",
        "  - **Setup:** `uv sync`",
        "  - **Test:** `uv run pytest`",
        "  - **Lint:** `uv run ruff check .`",
    ]
    assert top[-len(wanted):] == wanted
    for rel in ("AGENTS.md", "HANDOFF.md"):
        assert _block(root, rel) == top, rel


def test_r2_one_change_to_a_components_command_reaches_every_copy(plan, tmp_path, capsys):
    root = _repo(plan, tmp_path, WEB, API)
    manifest = root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace('test: "pnpm test"', 'test: "pnpm test --run"'))
    code, out = run_json(capsys, "link", "--check", str(root))
    assert code == 8 and sorted(out["error"]["changed"]) == FILES
    code, out = run_json(capsys, "link", str(root))
    assert code == 0 and sorted(out["changed"]) == FILES
    assert {"name": "web: test", "run": "pnpm test --run", "working-directory": "apps/web"} in _steps(root)
    for rel in ("AGENTS.md", "HANDOFF.md"):
        assert "  - **Test:** `pnpm test --run`" in _block(root, rel), rel
    assert run_json(capsys, "link", "--check", str(root))[0] == 0


def test_r2_a_component_taken_out_of_package_yaml_leaves_every_copy(plan, tmp_path, capsys):
    root = _repo(plan, tmp_path, WEB, API, names="web")
    manifest = root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace(API, ""))
    assert main(["link", str(root)]) == 0
    assert [step["name"] for step in _steps(root) if "working-directory" in step] == [
        "web: setup", "web: lint", "web: typecheck", "web: test"]
    assert not [line for line in _block(root, "AGENTS.md") if "api" in line]


def test_r2_a_package_without_components_keeps_the_steps_it_had(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    steps = yaml.safe_load((root / CI).read_text())["jobs"]["test"]["steps"]
    assert not [step for step in steps if "working-directory" in step or "name" in step]
    assert _block(root, "AGENTS.md") == blocks.command_lines(Package.load(root))
    assert not [line for line in _block(root, "AGENTS.md") if line.startswith(" ")]


def test_r2_validate_has_nothing_to_say_about_a_fresh_scaffolds_commands(plan, tmp_path, capsys):
    root = _repo(plan, tmp_path, WEB, API)
    _, report = run_json(capsys, "validate", str(root))
    said = [w for w in report["warnings"] + report["errors"] if "package.yaml" in w and "command" in w.lower()]
    assert said == [], said


def test_r2_an_unmarked_list_with_component_lines_isnt_compared_with_the_top_level_commands(plan, tmp_path, capsys):
    """A hand-written list: the component's **Test:** line (indented) is not the package's own test command."""
    root = _repo(plan, tmp_path, WEB, API)
    agents = root / "AGENTS.md"
    agents.write_text(agents.read_text().replace(blocks.MD_START + "\n", "").replace(blocks.MD_END + "\n", ""))
    pkg = Package.load(root)
    assert blocks.disagreements(pkg) == []
    agents.write_text(agents.read_text().replace("\n- **Test:** `", "\n- **Test:** `wrong && "))
    found = blocks.disagreements(Package.load(root))
    assert len(found) == 1 and found[0].startswith("AGENTS.md says Test: `wrong && ")


def test_r2_ci_leaves_out_a_top_level_command_that_does_nothing_or_isnt_set(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    manifest = root / "docs/planning/package.yaml"
    text = manifest.read_text()
    assert 'lint: "uv run ruff check ."' in text and 'setup: "uv sync"\n' in text
    manifest.write_text(text.replace('lint: "uv run ruff check ."', 'lint: "true"').replace('  setup: "uv sync"\n', ""))
    assert main(["link", str(root)]) == 0
    assert [step["run"] for step in _steps(root) if "run" in step] == ["uv run pytest"]
