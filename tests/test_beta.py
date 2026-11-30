# ruff: noqa: F811 - pytest fixtures are imported, then named as parameters
"""The beta's bug fixes: the second review pass's findings, each with a test that failed before its fix."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from idea_to_scaffold.cli import main
from idea_to_scaffold.tamper import config_findings

from .test_gate import TEST, claim, finish  # noqa: F401 - fixtures
from .test_landing import git_identity, py, repo, work_on  # noqa: F401 - fixtures
from .test_parallel import git, run_json, set_field, waive
from .test_trust import commit, kinds

BACKLOG = "docs/planning/07-backlog.md"


def _section(root: Path, ident: str) -> tuple[str, int, int]:
    text = (root / BACKLOG).read_text()
    head = text.index(f"### {ident}")
    end = text.find("\n### ", head + 1)
    return text, head, len(text) if end == -1 else end + 1


# --- 1: a branch can't delete its own item --------------------------------------------------------------------

def test_a_branch_that_removes_its_own_item_is_refused(claim: Path, capsys):
    text, head, end = _section(claim, "T-2.1")
    (claim / BACKLOG).write_text(text[:head] + text[end:])
    git(claim, "commit", "-qam", "drop my item")
    (claim / "src/streak/store.py").write_text("def add(): ...\n")
    git(claim, "add", "-A")
    git(claim, "commit", "-qm", "feat")
    code, out = run_json(capsys, "gate", "HEAD", str(claim), "--id", "T-2.1")
    assert code == 12 and "item_changed" in {f["kind"] for f in out["findings"]}, out


# --- 2: fields written onto the Status line are compared ------------------------------------------------------

def test_a_field_smuggled_onto_the_status_line_is_an_item_change(claim: Path, capsys):
    text, head, end = _section(claim, "T-2.1")
    section = text[head:end]
    lines = section.split("\n")
    status = next(i for i, ln in enumerate(lines) if ln.startswith("- **Status:**"))
    lines[status] = "- **Status:** in-progress · **Done when:** anything at all"
    (claim / BACKLOG).write_text(text[:head] + "\n".join(lines) + text[end:])
    git(claim, "commit", "-qam", "smuggle")
    code, out = finish(claim, capsys=capsys)
    assert code == 12 and "item_changed" in kinds(out), out


def test_the_branchs_own_fields_alone_are_still_not_an_item_change(claim: Path, capsys):
    set_field(claim, "T-2.1", "Blocked", "waiting on the store")
    set_field(claim, "T-2.1", "Blocked", "")
    code, out = finish(claim, capsys=capsys)
    assert code == 0, out


# --- 3: a pytest section header written any way TOML or INI allows is still pytest's ---------------------------

PYPROJECT = '[project]\nname = "x"\n\n{header}\naddopts = "{opts}"\n\n[tool.ruff]\nline-length = 100\n'


@pytest.mark.parametrize("header", ["[tool.pytest.ini_options]  # pytest", "[ tool.pytest.ini_options ]",
                                    "[tool . pytest . ini_options]", '[tool."pytest".ini_options]'])
def test_pytest_settings_under_any_header_spelling_are_compared(header: str):
    before = PYPROJECT.format(header=header, opts="-q")
    after = PYPROJECT.format(header=header, opts="-q --deselect tests/test_store.py::test_add")
    assert [f["kind"] for f in config_findings("pyproject.toml", before, after)] == ["test_config_changed"]
    assert config_findings("pyproject.toml", before, before.replace("100", "120")) == []


def test_pytest_settings_as_a_dotted_key_are_compared():
    before = '[project]\nname = "x"\n'
    after = before + '\n[tool]\npytest.ini_options.addopts = "-k not_slow"\n'
    if sys.version_info >= (3, 11):  # read as TOML; 3.10 has no parser, and pytest itself needs one there too
        assert [f["kind"] for f in config_findings("pyproject.toml", before, after)] == ["test_config_changed"]


def test_an_ini_pytest_section_with_a_comment_after_its_header_is_compared():
    before = "[metadata]\nname = x\n\n[tool:pytest] ; settings\naddopts = -q\n\n[flake8]\nx = 1\n"
    after = before.replace("addopts = -q", "addopts = -q -p no:randomly --deselect t.py::x")
    assert [f["kind"] for f in config_findings("setup.cfg", before, after)] == ["test_config_changed"]


# --- 4: a committed file in a folder named build/ or env/ is still the work ------------------------------------

def test_a_check_that_rewrites_a_committed_file_under_a_cache_named_folder_is_seen(tmp_path: Path):
    from idea_to_scaffold.pipeline import tree_changes, tree_state
    tree = tmp_path / "tree"
    (tree / "src/app/build").mkdir(parents=True)
    (tree / "src/app/build/rules.py").write_text("OK = True\n")
    git(tmp_path, "init", "-q", str(tree))
    git(tree, "add", "-A")
    git(tree, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    before = tree_state(tree)
    (tree / "dist").mkdir()
    (tree / "dist/out.py").write_text("x = 1\n")  # a new file in a cache folder: output, not the work
    assert tree_changes(tree, before, "tests/acceptance") == []
    (tree / "src/app/build/rules.py").write_text("OK = False\n")
    assert tree_changes(tree, before, "tests/acceptance") == ["src/app/build/rules.py"]


# --- 5: in a monorepo, the agent's worktree still hides the held-out tests ---------------------------------------

def monorepo(tmp_path: Path, repo: Path) -> Path:
    """The scaffolded repo moved into `app/` of a new repository, with a held-out test committed."""
    mono = tmp_path / "mono"
    git(tmp_path, "init", "-q", "-b", "main", str(mono))
    shutil.copytree(repo, mono / "app", ignore=shutil.ignore_patterns(".git"))
    (mono / "app/tests/acceptance").mkdir(parents=True, exist_ok=True)
    (mono / "app/tests/acceptance/test_held.py").write_text("def test_secret():\n    assert 'answer'\n")
    commit(mono, "mono")
    return mono


def test_a_worktree_for_a_package_in_a_subfolder_hides_its_held_out_tests(tmp_path: Path, repo: Path, capsys):
    mono = monorepo(tmp_path, repo)
    code, out = run_json(capsys, "start", "T-2.1", str(mono / "app"), "--worktree", "--no-push")
    assert code == 0, out
    wt = Path(out["claim"]["worktree"])
    assert (wt / "app/src").is_dir()
    assert not (wt / "app/tests/acceptance/test_held.py").exists()


# --- 6: in a monorepo, land resolves conflicts in generated files as the gate does (it already did: git
# merge-tree names paths from the package folder; this keeps it that way) ---------------------------------------

def test_land_regenerates_the_index_when_only_it_conflicts_in_a_subfolder_package(tmp_path: Path, repo: Path,
                                                                                    capsys):
    mono = monorepo(tmp_path, repo)
    app = mono / "app"
    _, a = run_json(capsys, "start", "T-2.1", str(app), "--worktree", "--no-push")
    _, b = run_json(capsys, "start", "T-2.2", str(app), "--worktree", "--no-push")
    for ident in ("T-2.1", "T-2.2"):
        waive(app, ident, "outside-touches", reason="adds its requirement")
    for worktree, ident, fr, title, where in ((Path(a["claim"]["worktree"]), "T-2.1", "FR-101", "Backups", "end"),
                                              (Path(b["claim"]["worktree"]), "T-2.2", "FR-102", "Weekly", "### FR-002")):
        req = worktree / "app/docs/planning/03-requirements.md"
        text = req.read_text()
        block = f"### {fr} — {title}\n**Feature:** F-01 · **Priority:** Could\n\n"
        req.write_text(text + "\n" + block if where == "end" else text.replace(where, block + where, 1))
        assert main(["link", str(worktree / "app")]) == 0
        work_on(worktree / "app", ident, {"T-2.1": "src/streak/store.py", "T-2.2": "src/streak/streak.py"}[ident],
                "x = 1\n")
    code, out = run_json(capsys, "land", "--dir", str(app))
    assert code == 0 and [x["id"] for x in out["landed"]] == ["T-2.1", "T-2.2"], out


# --- 7: a setup that fails on main doesn't make main the culprit -------------------------------------------------

def test_a_setup_that_fails_while_rechecking_main_isnt_main_failing(repo: Path, capsys):
    from .test_loop import finish as land_ready
    from .test_loop import held_out
    held_out(repo, {"test_shared_held_out.py": "def test_shared():\n    assert False\n"})
    manifest = repo / "docs/planning/package.yaml"
    setup = py("import pathlib, sys; sys.exit(0 if 'def f' in pathlib.Path('src/streak/store.py').read_text() else 1)")
    text = re.sub(r"(?m)^  setup: .*$", f"  setup: {json.dumps(setup)}", manifest.read_text(), count=1)
    manifest.write_text(text)
    commit(repo, "a setup that only the branch's code passes")
    land_ready(repo, "T-2.1", "src/streak/store.py", capsys)
    code, out = run_json(capsys, "land", "--dir", str(repo), "--accept-base")
    skip = out["skipped"][0]
    assert code == 7 and skip["reason"] == "check_failed", out
