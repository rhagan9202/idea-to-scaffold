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
from .test_landing import git_identity, py, remote, repo, work_on  # noqa: F401 - fixtures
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
    # a function, so re.sub leaves the backslashes of a Windows path (JSON-escaped) as they are
    text = re.sub(r"(?m)^  setup: .*$", lambda _: f"  setup: {json.dumps(setup)}", manifest.read_text(), count=1)
    manifest.write_text(text)
    commit(repo, "a setup that only the branch's code passes")
    land_ready(repo, "T-2.1", "src/streak/store.py", capsys)
    code, out = run_json(capsys, "land", "--dir", str(repo), "--accept-base")
    skip = out["skipped"][0]
    assert code == 7 and skip["reason"] == "check_failed", out


# --- minor: its heldout move is the lead's commit, so the next land trusts main ---------------------------------

def test_land_after_heldout_move_trusts_main(repo: Path, remote: Path, capsys):
    from .test_loop import finish as land_ready
    from .test_loop import held_out
    from .test_vendor import STORE
    held_out(repo, {"T-2.1/test_store_held_out.py": STORE})
    assert run_json(capsys, "land", "--dir", str(repo), "--accept-base")[0] in (0, 3)  # a person trusts main as it is
    code, out = run_json(capsys, "heldout", "move", "T-2.1", str(repo))
    assert code == 0, out
    land_ready(repo, "T-2.2", "src/streak/streak.py", capsys)
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert out.get("error", {}).get("code") != "base_untrusted" and all(
        s.get("reason") != "base_untrusted" for s in out.get("skipped", [])), out


# --- minor: in CI, a test-report finding doesn't name the held-out tests -----------------------------------------

def test_a_failures_hidden_finding_keeps_the_held_out_tests_names_out_of_the_log():
    from idea_to_scaffold.pr_gate import _without_held_out_names
    finding = {"kind": "failures_hidden", "check": "test", "command": "pytest",
               "tests": ["tests/acceptance/T-2.1/test_x.py::test_add_returns_5", "tests/test_store.py::test_add"],
               "message": "test exited 0, but pytest reported 2 failed (tests/acceptance/T-2.1/test_x.py::test_add_"
                          "returns_5, tests/test_store.py::test_add); something changed the exit status"}
    out = _without_held_out_names(finding, "tests/acceptance/", "tests/acceptance/")
    assert out["tests"] == ["tests/test_store.py::test_add"] and out["held_out_hidden"] == 1
    assert "test_add_returns_5" not in out["message"] and "tests/test_store.py::test_add" in out["message"]
    acceptance = {**finding, "check": "acceptance"}
    assert "test_store" not in _without_held_out_names(acceptance, "x/", "x/")["message"]
    plain = {**finding, "tests": ["tests/test_store.py::test_add"]}
    assert _without_held_out_names(plain, "tests/acceptance/", "tests/acceptance/") is plain


# --- minor: a worktree whose held-out tests can't be hidden isn't left claimed -----------------------------------

def test_a_failed_sparse_checkout_takes_the_claim_back(repo: Path, capsys, monkeypatch):
    import subprocess

    from idea_to_scaffold import start
    (repo / "tests/acceptance/T-2.1").mkdir(parents=True, exist_ok=True)
    (repo / "tests/acceptance/T-2.1/test_held.py").write_text("def test_x():\n    assert 1\n")
    commit(repo, "held-out")
    real = start.gitx.run

    def run(cwd, *args, **kwargs):
        if args and args[0] == "sparse-checkout":
            return subprocess.CompletedProcess(args, 1, "", "sparse-checkout: refused")
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(start.gitx, "run", run)
    code, out = run_json(capsys, "start", "T-2.1", str(repo), "--worktree")
    assert code != 0 and out["error"]["code"] == "git_error", out
    monkeypatch.setattr(start.gitx, "run", real)
    _, claims = run_json(capsys, "claims", str(repo))
    assert [c for c in claims["claims"] if c["id"] == "T-2.1"] == [], claims
    assert not (repo.parent / f"{repo.name}-T-2.1").exists()


# --- minor: scaffold sets commands.entry whenever it turns oracle mode on -----------------------------------------

@pytest.mark.parametrize("text", ["commands:\n  test: pytest\n", "name: x\ncommands:  # how to run it\n  test: pytest\n",
                                  "name: x\ncommands:\n  test: pytest\n\n\ngate: {}\n"])
def test_the_oracle_commands_go_into_a_commands_block_however_it_starts(text: str):
    from idea_to_scaffold.scaffold import _has_entry, _oracle_commands
    out = _oracle_commands(text, {"acceptance": "pytest tests/acceptance", "entry": "python -m app"})
    assert _has_entry(out) and "acceptance: \"pytest tests/acceptance\"" in out


def test_a_commands_block_its_cant_read_gets_no_oracle_mode():
    from idea_to_scaffold.scaffold import _has_entry, _oracle_commands
    assert not _has_entry(_oracle_commands("commands: {test: pytest}\n", {"acceptance": "a", "entry": "b"}))


# --- minor: the land ledger records the base the merge was checked on --------------------------------------------

def test_the_land_record_names_the_tip_it_merged_onto(repo: Path, capsys):
    from idea_to_scaffold import ledger
    from idea_to_scaffold.package import Package

    from .test_loop import finish as land_ready
    land_ready(repo, "T-2.1", "src/streak/store.py", capsys)
    before = git(repo, "rev-parse", "HEAD").strip()
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 0, out
    lines = (ledger.runs_dir(Package.load(repo)) / "T-2.1.jsonl").read_text().splitlines()
    landed = [json.loads(ln) for ln in lines if '"event": "land"' in ln][-1]
    assert landed["outcome"] == "landed" and landed["base"] == before != git(repo, "rev-parse", "HEAD").strip()


# --- minor: land --dry-run names one candidate of an adopted item as the one that would land ---------------------

def test_a_dry_run_says_only_the_first_passing_candidate_would_land(repo: Path, remote: Path, tmp_path: Path, capsys):
    from .test_vendor import vendor_branch
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": "def add(a, b):\n    return a + b\n"})
    vendor_branch(remote, tmp_path, "copilot/store", {"src/streak/store.py": "def add(a, b):\n    return b + a\n"})
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    assert run_json(capsys, "adopt", "copilot/store", "T-2.1", str(repo))[0] == 0
    _, out = run_json(capsys, "land", "--dir", str(repo), "--dry-run")
    reasons = [s["reason"] for s in out["skipped"] if s["id"] == "T-2.1"]
    assert reasons == ["dry_run", "not_tried"], out
