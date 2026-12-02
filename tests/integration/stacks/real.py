"""The stack skeletons with their real tools (pnpm, Vitest, ESLint, tsc): shared by the tests that run them.

They need the network, so they run only where it is asked for: CI's real-tools job sets ITS_REAL_TOOLS=1."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from string import Template

import pytest

ACCEPTANCE = "pnpm exec vitest run --config vitest.acceptance.config.ts"
SKELETONS = Path(__file__).resolve().parents[3] / "src/idea_to_scaffold/templates/stacks"
SKELETON = SKELETONS / "typescript"

real_tools = pytest.mark.skipif(os.environ.get("ITS_REAL_TOOLS") != "1",
                                reason="set ITS_REAL_TOOLS=1 (with pnpm on PATH) to run the skeleton's tools")


def run(root: Path, *command: str) -> subprocess.CompletedProcess:
    exe = shutil.which(command[0])
    assert exe, f"ITS_REAL_TOOLS=1 needs {command[0]} on PATH"  # asked for and missing is a failure, not a skip
    return subprocess.run([exe, *command[1:]], cwd=root, capture_output=True, text=True, timeout=600)


def install(root: Path, skeleton: str = "typescript") -> Path:
    """A skeleton in `root`, with its dependencies installed from the shipped lockfile."""
    shutil.copytree(SKELETONS / skeleton, root)
    for path in list(root.rglob("*.tmpl")):
        text = Template(path.read_text()).safe_substitute(slug="demo", summary="A demo.", runtime="22",
                                                          acceptance="tests/acceptance")
        path.with_suffix("").write_text(text)
        path.unlink()
    done = run(root, "pnpm", "install", "--frozen-lockfile")
    assert done.returncode == 0, done.stdout + done.stderr
    return root
