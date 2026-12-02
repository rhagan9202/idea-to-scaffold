"""`its new --stack react`, `its scaffold` for a React package, and its component tests run by the gate's own check
runner with real tools: in jsdom, with no browser and no network (R7)."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from idea_to_scaffold import fit, sandbox
from idea_to_scaffold.checks import Check, result_findings, run_check
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import Package
from idea_to_scaffold.scaffold import scaffold
from idea_to_scaffold.validate import validate

from .real import ACCEPTANCE, real_tools
from .real import run as _run
from .test_typescript_scaffold import _typescript

FILES = [".github/workflows/ci.yml", ".github/workflows/its-gate.yml", ".gitignore", "eslint.config.js", "index.html",
         "package.json", "pnpm-lock.yaml", "src/App.tsx", "src/main.tsx", "tests/App.test.tsx", "tsconfig.json",
         "vite.config.ts", "vitest.acceptance.config.ts", "vitest.config.ts", "vitest.setup.ts"]
COMMANDS = {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test", "lint": "pnpm typecheck && pnpm lint",
            "acceptance": ACCEPTANCE, "run": ""}
COUNTER = ('import { useState } from "react";\n\nexport function Counter() {\n  const [count, setCount] = useState(0);\n'
           "  return <button onClick={() => setCount(count + 1)}>Clicked {count} times</button>;\n}\n")
COUNTER_TEST = ('import { render, screen } from "@testing-library/react";\n'
                'import userEvent from "@testing-library/user-event";\nimport { expect, test } from "vitest";\n\n'
                'import { Counter } from "../src/Counter";\n\ntest("a click is counted", async () => {\n'
                "  render(<Counter />);\n"
                '  await userEvent.click(screen.getByRole("button"));\n'
                '  expect(screen.getByRole("button")).toHaveTextContent("Clicked EXPECTED times");\n});\n')


def _react(plan: Path, **settings: str) -> Path:
    """The Streak plan as a React package: TypeScript, with the React framework."""
    _typescript(plan, **settings)
    manifest = plan / "package.yaml"
    text = manifest.read_text()
    assert 'language: "typescript"' in text
    if "framework:" in text:
        lines = [('  framework: "react"' if ln.startswith("  framework:") else ln) for ln in text.splitlines()]
        text = "\n".join(lines) + "\n"
    else:
        text = text.replace('language: "typescript"', 'language: "typescript"\n  framework: "react"')
    manifest.write_text(text)
    return plan


def test_r7_new_writes_the_react_stacks_manifest(tmp_path, capsys):
    dest = tmp_path / "plan"
    assert main(["new", str(dest), "--stack", "react"]) == 0
    manifest = Package.load(dest).manifest
    assert (manifest["stack"]["language"], manifest["stack"]["framework"]) == ("typescript", "react")
    assert (manifest["stack"]["runtime"], manifest["stack"]["package_manager"]) == ("22", "pnpm")
    assert (manifest["stack"]["test"], manifest["stack"]["lint"]) == ("vitest", "eslint")
    assert manifest["commands"] == COMMANDS
    assert fit.warnings(Package.load(dest)) == []
    text = (dest / "package.yaml").read_text()
    assert ('  test: "pnpm test"   # component tests render into jsdom: no browser; vitest.config.ts leaves the '
            "held-out folder out\n") in text


def test_r7_new_for_typescript_alone_names_no_framework(tmp_path, capsys):
    assert main(["new", str(tmp_path / "plan"), "--stack", "typescript"]) == 0
    assert not Package.load(tmp_path / "plan").manifest["stack"].get("framework")


def test_r7_scaffold_writes_the_react_skeleton(plan, tmp_path):
    result = scaffold(_react(plan), tmp_path / "out", git=False)
    root = result.path
    assert not [w for w in result.warnings if "skeleton" in w]
    for rel in FILES:
        assert (root / rel).is_file(), rel
    assert not list(root.rglob("*.tmpl")) and not (root / "pyproject.toml").exists()
    assert not (root / "src/index.ts").exists() and not (root / "tests/smoke.test.ts").exists()
    data = json.loads((root / "package.json").read_text())
    assert data["name"] == "streak" and data["engines"] == {"node": ">=22"}
    assert {"react", "react-dom"} == set(data["dependencies"]) and "jsdom" in data["devDependencies"]
    assert "<title>streak</title>" in (root / "index.html").read_text()
    assert '"tests/acceptance/**"],' in (root / "vitest.config.ts").read_text()
    assert 'include: ["tests/acceptance/**/*.test.{ts,tsx}"]' in (root / "vitest.acceptance.config.ts").read_text()
    for workflow in ("ci.yml", "its-gate.yml"):  # the same workflows as the typescript skeleton
        text = (root / ".github/workflows" / workflow).read_text()
        assert text.count("      - run: corepack enable\n") == text.count("actions/setup-node@") == 2
        assert 'node-version: "22"' in text and "${" not in text.replace("${{", "")
    report = validate(Package.load(root))
    assert report.valid, report.errors
    assert fit.warnings(Package.load(root)) == []


def test_r7_typescript_with_no_framework_still_gets_the_typescript_skeleton(plan, tmp_path):
    root = scaffold(_typescript(plan), tmp_path / "out", git=False).path
    assert (root / "src/index.ts").is_file() and not (root / "src/App.tsx").exists()
    assert not (root / "vitest.setup.ts").exists() and not (root / "index.html").exists()


def test_r7_the_skeleton_follows_a_held_out_folder_of_another_name(plan, tmp_path):
    root = scaffold(_react(plan, acceptance_path="checks/held-out"), tmp_path / "out", git=False).path
    assert '"checks/held-out/**"],' in (root / "vitest.config.ts").read_text()
    assert 'include: ["checks/held-out/**/*.test.{ts,tsx}"]' in (root / "vitest.acceptance.config.ts").read_text()


def test_r7_the_workflows_are_the_typescript_skeletons():
    stacks = Path(__file__).resolve().parents[3] / "src/idea_to_scaffold/templates/stacks"
    for name in ("ci.yml", "its-gate.yml"):
        assert (stacks / "react/.github/workflows" / name).read_bytes() \
            == (stacks / "typescript/.github/workflows" / name).read_bytes()
    assert (stacks / "react/.gitignore").read_bytes() == (stacks / "typescript/.gitignore").read_bytes()


# --- with the real tools -------------------------------------------------------------------------------------------

@pytest.fixture
def repo(installed_react, tmp_path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(installed_react, root, symlinks=True)
    return root


def _counts(summary: dict) -> tuple[int, int, int, int, int]:
    return summary["tests"], summary["passed"], summary["failed"], summary["errors"], summary["skipped"]


def _counter(root: Path, expected: int) -> None:
    (root / "src/Counter.tsx").write_text(COUNTER)
    (root / "tests/Counter.test.tsx").write_text(COUNTER_TEST.replace("EXPECTED", str(expected)))


@real_tools
def test_r7_real_the_fresh_skeleton_passes_its_own_commands_and_builds(installed_react):
    for command in (("pnpm", "test"), ("pnpm", "typecheck"), ("pnpm", "lint"), ("pnpm", "build")):
        done = _run(installed_react, *command)
        assert done.returncode == 0, (command, done.stdout + done.stderr)
    shutil.rmtree(installed_react / "dist")


@real_tools
def test_r7_real_each_command_fails_on_what_it_is_there_to_catch(repo):
    _counter(repo, 2)  # one click is one, not two
    assert _run(repo, "pnpm", "test").returncode != 0
    _counter(repo, 1)
    assert _run(repo, "pnpm", "test").returncode == 0
    (repo / "src/Typed.tsx").write_text("export function Typed() {\n  const n: number = <p>three</p>;\n  return n;\n}\n")
    assert _run(repo, "pnpm", "typecheck").returncode != 0 and _run(repo, "pnpm", "test").returncode == 0
    (repo / "src/Typed.tsx").write_text(  # a hook called on a condition: only the rules of hooks catch it
        'import { useState } from "react";\n\nexport function Typed({ on }: { on: boolean }) {\n'
        "  if (on) {\n    const [n] = useState(0);\n    return <p>{n}</p>;\n  }\n  return <p>off</p>;\n}\n")
    assert _run(repo, "pnpm", "typecheck").returncode == 0
    lint = _run(repo, "pnpm", "lint")
    assert lint.returncode != 0 and "react-hooks/rules-of-hooks" in lint.stdout + lint.stderr


@real_tools
def test_r7_real_the_gate_reads_a_component_tests_results(repo):
    _counter(repo, 1)
    result = run_check(Check("test", "pnpm test"), repo)
    assert result["passed"], result
    assert result["results"]["runner"] == "vitest" and _counts(result["results"]) == (2, 2, 0, 0, 0)
    assert result_findings([result]) == []


@real_tools
def test_r7_real_a_failing_component_test_is_named_with_what_it_expected(repo):
    _counter(repo, 2)
    result = run_check(Check("test", "pnpm test"), repo)
    assert not result["passed"] and _counts(result["results"]) == (2, 1, 1, 0, 0), result
    assert result["results"]["failed_tests"] == ["tests/Counter.test.tsx > a click is counted"]
    message = result["results"]["failure_messages"][0]["message"]
    assert "Clicked 2 times" in message and "Clicked 1 times" in message, message


@real_tools
def test_r7_real_component_tests_run_in_jsdom_inside_the_test_process(repo):
    (repo / "tests/dom.test.tsx").write_text(
        'import { expect, test } from "vitest";\n\ntest("the document is jsdom\'s", () => {\n'
        '  expect(navigator.userAgent).toContain("jsdom");\n'
        '  expect(typeof process.pid).toBe("number");\n'  # a DOM and Node in one process: no browser was started
        '  document.body.innerHTML = "<p>hi</p>";\n  expect(document.querySelector("p")?.textContent).toBe("hi");\n});\n')
    result = run_check(Check("test", "pnpm test"), repo)
    assert result["passed"] and _counts(result["results"]) == (2, 2, 0, 0, 0), result


@real_tools
def test_r7_real_one_tests_components_are_gone_from_the_next(repo):
    (repo / "tests/clean.test.tsx").write_text(
        'import { render, screen } from "@testing-library/react";\nimport { expect, test } from "vitest";\n\n'
        'import { App } from "../src/App";\n\ntest("first renders the app", () => {\n  render(<App />);\n'
        '  expect(screen.getAllByRole("heading")).toHaveLength(1);\n});\n\n'
        'test("second starts with an empty document", () => {\n'
        '  expect(screen.queryAllByRole("heading")).toHaveLength(0);\n});\n')
    result = run_check(Check("test", "pnpm test"), repo)
    assert result["passed"] and _counts(result["results"]) == (3, 3, 0, 0, 0), result


@real_tools
def test_r7_real_component_tests_pass_in_the_gates_sandbox_with_no_network(repo):
    """The sandbox takes the network away, so a test that needed a browser or a server elsewhere would fail."""
    if not sys.platform.startswith("linux"):
        pytest.skip("checks run sandboxed on Linux only")
    assert sandbox.available(), "ITS_REAL_TOOLS=1 on Linux needs unprivileged user namespaces for the sandbox"
    _counter(repo, 1)
    (repo / "tests/offline.test.tsx").write_text(
        'import { expect, test } from "vitest";\n\ntest("there is no network", async () => {\n'
        '  await expect(fetch("https://registry.npmjs.org/")).rejects.toThrow();\n});\n')
    box = sandbox.Sandbox("require", [], network=False)
    assert box.active
    result = run_check(Check("test", "pnpm test"), repo, sandbox=box)
    assert result["passed"] and _counts(result["results"]) == (3, 3, 0, 0, 0), result
    assert result["sandbox"] == "on"


@real_tools
def test_r7_real_held_out_component_tests_run_with_the_acceptance_command_only(repo):
    held = repo / "tests/acceptance/T-1.1/held.test.tsx"
    held.parent.mkdir(parents=True)
    held.write_text('import { render, screen } from "@testing-library/react";\nimport { expect, test } from "vitest";\n\n'
                    'import { App } from "../../../src/App";\n\ntest("held out", () => {\n  render(<App />);\n'
                    '  expect(screen.getByRole("heading")).toHaveTextContent("Not this");\n});\n')
    assert run_check(Check("test", "pnpm test"), repo)["passed"]  # the failing held-out test isn't the test command's
    failed = run_check(Check("acceptance", ACCEPTANCE), repo)
    assert not failed["passed"] and failed["results"]["failed_tests"] == ["tests/acceptance/T-1.1/held.test.tsx > held out"]
    held.write_text(held.read_text().replace("Not this", "It works"))
    passed = run_check(Check("acceptance", ACCEPTANCE), repo)
    assert passed["passed"] and _counts(passed["results"]) == (1, 1, 0, 0, 0), passed
