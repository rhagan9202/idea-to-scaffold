"""The end-to-end runner in a full-stack scaffold, and the gate settings that run the held-out tests with it from
outside the tree (R8)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

from idea_to_scaffold.checks import Check, run_check
from idea_to_scaffold.gate import Policy
from idea_to_scaffold.package import E2E_ACCEPTANCE, E2E_SETUP, Package, templates_dir
from idea_to_scaffold.scaffold import E2E_BLOCK, SERVICES_BLOCK, scaffold
from idea_to_scaffold.validate import validate

from .test_fullstack_end_to_end import fullstack_plan  # noqa: F401 - fixture
from .test_fullstack_scaffold import API, WEB, _components

FILES = ["e2e/package.json", "e2e/playwright.config.ts", "e2e/pnpm-lock.yaml"]


def test_r8_a_fullstack_scaffold_has_the_runner_as_it_is_shipped(fullstack_plan, tmp_path):  # noqa: F811
    result = scaffold(fullstack_plan, tmp_path / "out", git=False)
    for rel in FILES:
        assert rel in result.files, rel
        shipped = (templates_dir() / "workspace" / rel).read_bytes().replace(b"\r\n", b"\n")
        assert (result.path / rel).read_bytes() == shipped, rel


def test_r8_the_runner_is_not_a_member_of_the_pnpm_workspace(fullstack_plan, tmp_path):  # noqa: F811
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    assert yaml.safe_load((root / "pnpm-workspace.yaml").read_text(encoding="utf-8"))["packages"] == ["apps/web"]
    assert "--ignore-workspace" in E2E_SETUP


def test_r8_a_fullstack_scaffolds_gate_runs_the_held_out_tests_outside_the_tree(fullstack_plan, tmp_path):  # noqa: F811
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    pkg = Package.load(root)
    policy = Policy.of(pkg.manifest, "test")
    assert policy.acceptance_run == "black-box"
    assert policy.commands["acceptance"] == E2E_ACCEPTANCE and policy.commands["setup"] == E2E_SETUP
    text = (root / "docs/planning/package.yaml").read_text(encoding="utf-8")
    assert text.endswith(E2E_BLOCK + SERVICES_BLOCK) and text.count("acceptance_run:") == 1
    assert "ITS_HELD_OUT" in E2E_BLOCK and "outside the tree" in E2E_BLOCK


def test_r8_a_fullstack_scaffold_is_valid_and_has_nothing_to_say_about_its_held_out_tests(fullstack_plan, tmp_path):  # noqa: F811
    root = scaffold(fullstack_plan, tmp_path / "out", git=False).path
    report = validate(Package.load(root))
    assert not report.errors, report.errors
    assert not [w for w in report.warnings if "acceptance" in str(w)], report.warnings


def test_r8_a_plan_with_components_and_no_acceptance_command_still_gets_the_runner(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False).path
    for rel in FILES:
        assert (root / rel).is_file(), rel
    assert Policy.of(Package.load(root).manifest, "test").acceptance_run == "black-box"


def test_r8_a_scaffold_of_one_stack_has_no_runner_and_keeps_its_oracle(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    assert not (root / "e2e").exists()
    assert Policy.of(Package.load(root).manifest, "test").acceptance_run == "oracle"


SEES = ("import os, sys; from pathlib import Path; "
        "box = Path(os.environ['ITS_HELD_OUT']); "
        "sys.exit(0 if (box / 'T-1.1/a.spec.ts').is_file() and box == Path(sys.argv[-1]) "
        "and Path(os.environ['ITS_TREE']).resolve() == Path.cwd().resolve() else 3)")


def _python(code: str) -> str:
    import subprocess
    return subprocess.list2cmdline([sys.executable, "-c", code]) if os.name == "nt" else f"'{sys.executable}' -c \"{code}\""


def test_r8_a_black_box_check_is_told_where_the_held_out_tests_are(tmp_path: Path):
    box, tree = tmp_path / "box", tmp_path / "tree"
    (box / "T-1.1").mkdir(parents=True)
    (box / "T-1.1/a.spec.ts").write_text("// held out\n", encoding="utf-8")
    tree.mkdir()
    result = run_check(Check("acceptance", _python(SEES)), tree, black_box=box)
    assert result["passed"], result


def test_r8_a_check_in_the_tree_is_told_of_no_such_folder(tmp_path: Path):
    code = "import os, sys; sys.exit(3 if 'ITS_HELD_OUT' in os.environ or 'ITS_TREE' in os.environ else 0)"
    assert run_check(Check("test", _python(code)), tmp_path)["passed"]
