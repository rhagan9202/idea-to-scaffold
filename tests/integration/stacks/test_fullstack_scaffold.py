"""`its scaffold` for a package that declares components: each gets its skeleton in its own folder, and the root
gets what they share (R2). Then the scaffolded repository with real tools."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from idea_to_scaffold.package import Package, templates_dir
from idea_to_scaffold.scaffold import scaffold
from idea_to_scaffold.validate import validate

from .real import real_tools
from .real import run as _run

WEB = '  web: {path: apps/web, language: typescript, framework: react, commands: {setup: "pnpm install ' \
      '--frozen-lockfile", test: "pnpm test", lint: "pnpm lint", typecheck: "pnpm typecheck"}}\n'
API = '  api: {path: apps/api, language: python, commands: {setup: "uv sync", test: "uv run pytest", ' \
      'lint: "uv run ruff check ."}}\n'
REACT = ["README.md", "eslint.config.js", "index.html", "package.json", "pnpm-lock.yaml", "src/App.tsx", "src/main.tsx",
         "tests/App.test.tsx", "tsconfig.json", "vite.config.ts", "vitest.acceptance.config.ts", "vitest.config.ts",
         "vitest.setup.ts"]
ROOT = [".github/workflows/ci.yml", ".github/workflows/its-gate.yml", ".gitignore", "AGENTS.md", "HANDOFF.md",
        "README.md", "docs/planning/package.yaml"]


def _components(plan: Path, *entries: str, names: str = "web, api") -> Path:
    """The Streak plan with `entries` as its components, and every open item naming `names`."""
    manifest = plan / "package.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\ncomponents:\n" + "".join(entries), encoding="utf-8")
    backlog = plan / "planning/07-backlog.md"
    out = []
    for line in backlog.read_text(encoding="utf-8").splitlines():
        out.append(line)
        if "**Status:**" in line:
            out.append(f"- **Components:** {names}")
    backlog.write_text("\n".join(out) + "\n", encoding="utf-8")
    return plan


def _files(root: Path, folder: str) -> list[str]:
    base = root / folder
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())


def _shipped(stack: str) -> bytes:
    """A skeleton's lockfile as its scaffolds have it: with `\\n` line ends, whatever git checked the template out with."""
    return (templates_dir() / "stacks" / stack / "pnpm-lock.yaml").read_bytes().replace(b"\r\n", b"\n")


def test_r2_each_component_gets_its_skeleton_in_its_own_folder(plan, tmp_path):
    result = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False)
    root = result.path
    assert not [w for w in result.warnings if "skeleton" in w], result.warnings
    assert _files(root, "apps/web") == REACT
    assert _files(root, "apps/api") == ["README.md", "pyproject.toml", "src/streak_api/__init__.py",
                                        "src/streak_api/__main__.py", "tests/test_smoke.py", "uv.lock"]
    for rel in ROOT:
        assert (root / rel).is_file(), rel
    assert not list(root.rglob("*.tmpl"))
    assert sorted(set(result.files)) == sorted(result.files)  # nothing written twice
    for rel in [f"apps/web/{name}" for name in REACT] + ["apps/api/pyproject.toml", "pnpm-workspace.yaml", ".gitignore"]:
        assert rel in result.files, rel


def test_r2_the_root_holds_no_program_of_its_own(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    for rel in ("pyproject.toml", "package.json", "pnpm-lock.yaml", "src", "tests", "tsconfig.json"):
        assert not (root / rel).exists(), rel
    assert not (root / "apps/web/.github").exists() and not (root / "apps/api/.github").exists()
    assert not (root / "apps/web/.gitignore").exists() and not (root / "apps/api/.gitignore").exists()


def test_r2_each_components_files_are_filled_in_for_that_component(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    web = json.loads((root / "apps/web/package.json").read_text())
    assert web["name"] == "streak-web" and web["engines"] == {"node": ">=22"}
    assert "<title>streak-web</title>" in (root / "apps/web/index.html").read_text()
    assert '"tests/acceptance/**"],' in (root / "apps/web/vitest.config.ts").read_text()
    pyproject = (root / "apps/api/pyproject.toml").read_text()
    assert 'name = "streak-api"' in pyproject and 'requires-python = ">=3.12"' in pyproject
    assert 'packages = ["src/streak_api"]' in pyproject and 'target-version = "py312"' in pyproject
    assert (root / "apps/api/tests/test_smoke.py").read_text().startswith("import streak_api\n")
    for path in root.rglob("*"):
        if path.is_file() and "docs" not in path.parts and path.suffix != ".md":
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"\$\{(?!\{)\w+\}", text.replace("${{", "")) or path.name == "App.test.tsx", path


def test_r2_a_components_lockfile_is_its_skeletons_unchanged(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    assert (root / "apps/web/pnpm-lock.yaml").read_bytes() == _shipped("react")


def test_r2_the_typescript_components_are_a_pnpm_workspace_with_a_lockfile_each(plan, tmp_path):
    lib = '  shared: {path: packages/shared, language: typescript, commands: {test: "pnpm test"}}\n'
    root = scaffold(_components(plan, WEB, API, lib), tmp_path / "out", git=False).path
    workspace = yaml.safe_load((root / "pnpm-workspace.yaml").read_text())
    assert workspace == {"packages": ["apps/web", "packages/shared"], "sharedWorkspaceLockfile": False}
    assert (root / "packages/shared/src/index.ts").is_file() and not (root / "packages/shared/src/App.tsx").exists()
    assert json.loads((root / "packages/shared/package.json").read_text())["name"] == "streak-shared"
    assert (root / "packages/shared/pnpm-lock.yaml").read_bytes() == _shipped("typescript")


def test_r2_a_repository_of_python_components_has_no_pnpm_workspace(plan, tmp_path):
    root = scaffold(_components(plan, API, names="api"), tmp_path / "out", git=False).path
    assert not (root / "pnpm-workspace.yaml").exists()
    assert (root / "apps/api/pyproject.toml").is_file() and (root / ".gitignore").is_file()


def test_r2_the_workflows_set_up_both_toolchains_and_the_gate(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    for name, jobs in (("ci.yml", 2), ("its-gate.yml", 2)):
        text = (root / ".github/workflows" / name).read_text()
        assert yaml.safe_load(text)["jobs"]
        assert text.count('node-version: "22"') == text.count('python-version: "3.12"') == jobs
        assert text.count("      - run: corepack enable\n") == jobs
        assert "astral-sh/setup-uv@" in text and "${" not in text.replace("${{", "")
    gate = (root / ".github/workflows/its-gate.yml").read_text()
    assert "its gate \"$HEAD_SHA\" . --require-item --stage changes" in gate and "ITS_SANDBOX: require" in gate


def test_r2_the_root_ignores_what_every_components_tools_write(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=True).path
    for rel in ("node_modules/x.js", "apps/web/node_modules/x.js", "apps/web/dist/index.html", "apps/api/.venv/pyvenv.cfg",
                "apps/api/src/streak_api/__pycache__/x.pyc", "apps/api/.ruff_cache/x", "apps/web/.env"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x\n")
    (root / "apps/api/tests/fixtures").mkdir()
    (root / "apps/api/tests/fixtures/.env").write_text("A=1\n")
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root, capture_output=True,
                            text=True, check=True).stdout
    assert status.split() == ["??", "apps/api/tests/fixtures/.env"], status


def test_r2_the_scaffolded_repository_is_a_valid_package_with_its_components(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    pkg = Package.load(root)
    report = validate(pkg)
    assert report.valid, report.errors
    assert [(c.name, c.path, c.language, c.framework) for c in pkg.components.items] == [
        ("web", "apps/web", "typescript", "react"), ("api", "apps/api", "python", "")]
    manifest = (root / "docs/planning/package.yaml").read_text()
    assert "acceptance_run: oracle" not in manifest and "  entry:" not in manifest  # no one program to drive


@pytest.mark.parametrize("path", ["web", "services/front end/web"])
def test_r2_a_component_can_live_in_any_folder(plan, tmp_path, path):
    web = WEB.replace("apps/web", json.dumps(path))
    root = scaffold(_components(plan, web, names="web"), tmp_path / "out", git=False).path
    assert _files(root, path) == REACT
    assert yaml.safe_load((root / "pnpm-workspace.yaml").read_text())["packages"] == [path]


def test_r2_a_typescript_component_with_no_framework_gets_the_typescript_skeleton(plan, tmp_path):
    web = WEB.replace("framework: react, ", "")
    root = scaffold(_components(plan, web, names="web"), tmp_path / "out", git=False).path
    assert (root / "apps/web/src/index.ts").is_file() and not (root / "apps/web/src/App.tsx").exists()


def test_r2_a_package_without_components_is_scaffolded_as_before(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    assert (root / "pyproject.toml").is_file() and (root / "src/streak/__init__.py").is_file()
    assert not (root / "pnpm-workspace.yaml").exists() and not (root / "apps").exists()
    assert "acceptance_run: oracle" in (root / "docs/planning/package.yaml").read_text()


def _unpinned(monkeypatch) -> None:
    from idea_to_scaffold import scaffold as module
    monkeypatch.setattr(module, "_its_commit", lambda: None)
    monkeypatch.setattr(module, "_its_release", lambda: None)


def _pin_warnings(result) -> list[str]:
    return [w for w in result.warnings if w.startswith("CI installs its unpinned")]


def test_r2_a_scaffold_whose_workflows_install_its_unpinned_says_so_once(plan, tmp_path, monkeypatch):
    _unpinned(monkeypatch)
    assert len(_pin_warnings(scaffold(_components(plan, WEB, API), tmp_path / "out", git=False))) == 1


def test_r2_a_pinned_scaffold_has_no_such_warning(plan, tmp_path, monkeypatch):
    _unpinned(monkeypatch)
    manifest = plan / "package.yaml"
    manifest.write_text(manifest.read_text() + '\nits_source: "git+https://example.test/its@v1"\n')
    result = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False)
    assert _pin_warnings(result) == []
    assert 'uvx --from "git+https://example.test/its@v1" its validate .' in (
        result.path / ".github/workflows/ci.yml").read_text()


def test_a_skeleton_with_no_workflow_has_no_pin_to_warn_about(plan, tmp_path, monkeypatch):
    _unpinned(monkeypatch)
    manifest = plan / "package.yaml"
    manifest.write_text(manifest.read_text().replace('language: "python"', 'language: "rust"'))
    result = scaffold(plan, tmp_path / "out", git=False)
    assert [w for w in result.warnings if "generic skeleton" in w] and _pin_warnings(result) == []


# --- with the real tools ---------------------------------------------------------------------------------------------

@real_tools
def test_r2_real_the_web_component_installs_from_its_shipped_lockfile_and_passes_its_commands(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=True).path
    web = root / "apps/web"
    before = (web / "pnpm-lock.yaml").read_bytes()
    for command in (("pnpm", "install", "--frozen-lockfile"), ("pnpm", "test"), ("pnpm", "typecheck"),
                    ("pnpm", "lint"), ("pnpm", "build")):
        done = _run(web, *command)
        assert done.returncode == 0, (command, done.stdout + done.stderr)
    assert (web / "pnpm-lock.yaml").read_bytes() == before and not (root / "pnpm-lock.yaml").exists()
    status = _run(root, "git", "status", "--porcelain", "--untracked-files=all").stdout
    assert status == "", status  # the tools left nothing git sees
