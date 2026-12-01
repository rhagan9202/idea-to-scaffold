"""`its new --stack typescript` and `its scaffold` for a TypeScript package, and the skeleton run with real tools (R2)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from string import Template

import pytest

from idea_to_scaffold import fit
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import Package
from idea_to_scaffold.scaffold import scaffold
from idea_to_scaffold.validate import validate

FILES = [".github/workflows/ci.yml", ".github/workflows/its-gate.yml", ".gitignore", "eslint.config.js",
         "package.json", "pnpm-lock.yaml", "src/index.ts", "tests/smoke.test.ts", "tsconfig.json",
         "vitest.acceptance.config.ts", "vitest.config.ts"]
ACCEPTANCE = "pnpm exec vitest run --config vitest.acceptance.config.ts"

# The skeleton with pnpm, Vitest, ESLint and tsc themselves: needs the network, so only where it is asked for (CI's
# real-tools job sets ITS_REAL_TOOLS=1).
real_tools = pytest.mark.skipif(os.environ.get("ITS_REAL_TOOLS") != "1",
                                reason="set ITS_REAL_TOOLS=1 (with pnpm on PATH) to run the skeleton's tools")


def _typescript(plan: Path, **settings: str) -> Path:  # acceptance="" leaves commands.acceptance unset
    """The Streak plan as a TypeScript package."""
    manifest = plan / "package.yaml"
    text = manifest.read_text()
    text = text.replace('language: "python"', f'language: "{settings.get("language", "typescript")}"')
    text = text.replace('runtime: "3.12"', 'runtime: "22"')
    text = text.replace('setup: "uv sync"', 'setup: "pnpm install --frozen-lockfile"')
    text = text.replace('test: "uv run pytest"', 'test: "pnpm test"')
    text = text.replace('lint: "uv run ruff check ."', 'lint: "pnpm typecheck && pnpm lint"')
    text = text.replace('run: "uv run python -m streak --help"', 'run: ""')
    if settings.get("acceptance", True):
        text = text.replace("commands:\n", f"commands:\n  acceptance: {json.dumps(ACCEPTANCE)}\n", 1)
    if "acceptance_path" in settings:
        text += f"\ngate:\n  acceptance_path: {settings['acceptance_path']}\n"
    manifest.write_text(text)
    return plan


def test_r2_new_writes_the_typescript_stacks_manifest(tmp_path, capsys):
    dest = tmp_path / "plan"
    assert main(["new", str(dest), "--stack", "typescript"]) == 0
    manifest = Package.load(dest).manifest
    assert manifest["stack"]["language"] == "typescript" and manifest["stack"]["runtime"] == "22"
    assert manifest["stack"]["package_manager"] == "pnpm"
    assert (manifest["stack"]["test"], manifest["stack"]["lint"]) == ("vitest", "eslint")
    assert manifest["commands"] == {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test",
                                    "lint": "pnpm typecheck && pnpm lint", "acceptance": ACCEPTANCE, "run": ""}
    assert fit.warnings(Package.load(dest)) == []
    text = (dest / "package.yaml").read_text()
    assert '  lint: "pnpm typecheck && pnpm lint"   # type-checks (tsc --noEmit), then ESLint\n' in text


def test_r2_new_refuses_a_stack_it_has_no_skeleton_for(tmp_path, capsys):
    assert main(["new", str(tmp_path / "plan"), "--stack", "rust"]) == 2
    error = capsys.readouterr().err.replace("'", "")  # argparse quotes the choices on some Python versions only
    assert "argument --stack: invalid choice: rust (choose from python, node, typescript)" in error
    assert not (tmp_path / "plan").exists()


@pytest.mark.parametrize("language", ["typescript", "ts"])
def test_r2_scaffold_writes_the_typescript_skeleton(plan, tmp_path, language):
    result = scaffold(_typescript(plan, language=language), tmp_path / "out", git=False)
    root = result.path
    assert not [w for w in result.warnings if "skeleton" in w]
    for rel in FILES:
        assert (root / rel).is_file(), rel
    assert not list(root.rglob("*.tmpl")) and not (root / "pyproject.toml").exists()
    data = json.loads((root / "package.json").read_text())
    assert data["name"] == "streak" and data["engines"] == {"node": ">=22"}
    assert data["scripts"] == {"test": "vitest run", "lint": "eslint .", "typecheck": "tsc --noEmit"}
    assert '"tests/acceptance/**"],' in (root / "vitest.config.ts").read_text()
    assert 'include: ["tests/acceptance/**/*.test.ts"]' in (root / "vitest.acceptance.config.ts").read_text()
    ci = (root / ".github/workflows/ci.yml").read_text()
    assert ("      - run: pnpm install --frozen-lockfile\n      - run: pnpm typecheck && pnpm lint\n"
            "      - run: pnpm test\n") in ci
    for workflow in ("ci.yml", "its-gate.yml"):  # every job that runs the project's commands has pnpm
        text = (root / ".github/workflows" / workflow).read_text()
        assert text.count("      - run: corepack enable\n") == text.count("actions/setup-node@") == 2
        assert 'node-version: "22"' in text and "${" not in text.replace("${{", "")
    assert "node_modules/" in (root / ".gitignore").read_text().splitlines()
    report = validate(Package.load(root))
    assert report.valid, report.errors
    assert fit.warnings(Package.load(root)) == []


def test_r2_validate_suggests_the_stacks_acceptance_command_when_none_is_set(plan, tmp_path):
    root = scaffold(_typescript(plan, acceptance=""), tmp_path / "out", git=False).path
    found = [w for w in fit.warnings(Package.load(root)) if "commands.acceptance isn't set" in w]
    assert len(found) == 1 and found[0].endswith(f"for this stack: acceptance: '{ACCEPTANCE}'"), found


def test_r2_the_skeleton_follows_a_held_out_folder_of_another_name(plan, tmp_path):
    root = scaffold(_typescript(plan, acceptance_path="checks/held-out"), tmp_path / "out", git=False).path
    assert '"checks/held-out/**"],' in (root / "vitest.config.ts").read_text()
    assert 'include: ["checks/held-out/**/*.test.ts"]' in (root / "vitest.acceptance.config.ts").read_text()


def _run(root: Path, *command: str) -> subprocess.CompletedProcess:
    exe = shutil.which(command[0])
    assert exe, f"ITS_REAL_TOOLS=1 needs {command[0]} on PATH"  # asked for and missing is a failure, not a skip
    return subprocess.run([exe, *command[1:]], cwd=root, capture_output=True, text=True, timeout=600)


@pytest.fixture(scope="module")
def installed(tmp_path_factory) -> Path:
    """A scaffolded TypeScript repository with its dependencies installed from the shipped lockfile."""
    root = tmp_path_factory.mktemp("ts") / "repo"
    shutil.copytree(Path(__file__).resolve().parents[3] / "src/idea_to_scaffold/templates/stacks/typescript", root)
    for path in list(root.rglob("*.tmpl")):
        text = Template(path.read_text()).safe_substitute(slug="demo", summary="A demo.", runtime="22",
                                                          acceptance="tests/acceptance")
        path.with_suffix("").write_text(text)
        path.unlink()
    done = _run(root, "pnpm", "install", "--frozen-lockfile")
    assert done.returncode == 0, done.stdout + done.stderr
    return root


@real_tools
def test_r2_real_the_fresh_skeleton_passes_its_own_commands(installed):
    for command in (("pnpm", "test"), ("pnpm", "typecheck"), ("pnpm", "lint")):
        done = _run(installed, *command)
        assert done.returncode == 0, (command, done.stdout + done.stderr)


@real_tools
def test_r2_real_each_command_fails_on_what_it_is_there_to_catch(installed, tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(installed, root, symlinks=True)
    (root / "tests/fails.test.ts").write_text(
        'import { expect, test } from "vitest";\n\ntest("fails", () => {\n  expect(1 + 1).toBe(3);\n});\n')
    assert _run(root, "pnpm", "test").returncode != 0
    (root / "tests/fails.test.ts").unlink()
    (root / "src/typed.ts").write_text('export const count: number = "three";\n')
    assert _run(root, "pnpm", "typecheck").returncode != 0 and _run(root, "pnpm", "test").returncode == 0
    (root / "src/typed.ts").write_text("export function f(): number {\n  const unused = 1;\n  return 2;\n}\n")
    assert _run(root, "pnpm", "lint").returncode != 0 and _run(root, "pnpm", "typecheck").returncode == 0


@real_tools
def test_r2_real_held_out_tests_run_with_the_acceptance_command_and_never_with_the_test_command(installed, tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(installed, root, symlinks=True)
    assert _run(root, *ACCEPTANCE.split()).returncode != 0  # no held-out test yet: nothing ran, which is a failure
    held = root / "tests/acceptance/T-1.1/held.test.ts"
    held.parent.mkdir(parents=True)
    held.write_text('import { expect, test } from "vitest";\n\ntest("held out", () => {\n  expect(1).toBe(2);\n});\n')
    assert _run(root, "pnpm", "test").returncode == 0  # the failing held-out test isn't part of the test command
    failed = _run(root, *ACCEPTANCE.split())
    assert failed.returncode != 0 and "held.test.ts" in failed.stdout + failed.stderr
    held.write_text('import { expect, test } from "vitest";\n\ntest("held out", () => {\n  expect(1).toBe(1);\n});\n')
    assert _run(root, *ACCEPTANCE.split()).returncode == 0
