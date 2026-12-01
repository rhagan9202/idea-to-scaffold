"""The gate runs the checks of the components a branch touches, each in its own folder (R4)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from idea_to_scaffold import judge
from idea_to_scaffold.checks import Check
from idea_to_scaffold.cli import main

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field

# A component's check passes while its ok.txt says ok, read from the folder the check runs in.
OK = py("import pathlib, sys; sys.exit(0 if pathlib.Path('ok.txt').read_text().strip() == 'ok' else 1)")
LINT = py("import pathlib, sys; sys.exit(pathlib.Path('ok.txt').read_text().strip() != 'ok')")
SETUP = py("import pathlib; assert pathlib.Path('ok.txt').is_file()")


def _components(**extra: str) -> str:
    def entry(name: str, more: str = "") -> str:
        return (f"  {name}:\n    path: apps/{name}\n    language: python\n    commands:\n"
                f"      setup: {json.dumps(SETUP)}\n      test: {json.dumps(OK)}\n      lint: {json.dumps(LINT)}\n{more}")
    return "components:\n" + entry("web", extra.get("web", "")) + entry("api", extra.get("api", ""))


@pytest.fixture
def mono(repo: Path) -> Path:  # noqa: F811
    """The scaffolded repository with two components on main, and T-2.1 free to change them."""
    manifest = repo / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text() + "\n" + _components())
    for name in ("web", "api"):
        (repo / f"apps/{name}").mkdir(parents=True)
        (repo / f"apps/{name}/ok.txt").write_text("ok\n")
    (repo / "shared.cfg").write_text("one\n")
    set_field(repo, "T-2.1", "Touches", "`apps/**`, `shared.cfg`, `README.md`, `docs/guide.md`, `src/streak/store.py`")
    set_field(repo, "T-2.1", "Components", "web, api")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "components")
    return repo


def _branch(root: Path, files: dict[str, str]) -> None:
    git(root, "checkout", "-q", "-b", "claude/T-2.1-work")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "work [T-2.1]")


def _gate(capsys, root: Path, *flags: str) -> tuple[int, dict]:
    return run_json(capsys, "gate", "HEAD", str(root), *flags)


def _names(out: dict) -> list[str]:
    return [c["name"] for c in out["checks"]]


def test_r4_a_branch_that_changes_one_component_runs_only_its_checks(mono, capsys):
    _branch(mono, {"apps/api/app.py": "x = 1\n"})
    code, out = _gate(capsys, mono)
    assert code == 0 and out["passed"], out
    assert [n for n in _names(out) if ":" in n] == ["api:test", "api:lint"]
    assert out["components"] == {"declared": ["web", "api"], "ran": ["api"],
                                 "reasons": {"api": "apps/api/app.py changed"}, "everything": None}
    capsys.readouterr()
    assert main(["gate", "HEAD", str(mono)]) == 0
    text = capsys.readouterr().out
    assert "  components: api ran its checks; web untouched\n" in text and "  ok: api:test: " in text
    assert "web:test" not in text


def test_r4_a_component_check_runs_in_its_components_folder_and_can_fail_the_gate(mono, capsys):
    _branch(mono, {"apps/api/ok.txt": "broken\n"})
    code, out = _gate(capsys, mono)
    assert code == 5 and not out["passed"] and out["reason"] == "check_failed", out
    assert out["message"] == "api:test failed"
    failed = [c for c in out["checks"] if not c["passed"]]
    assert [c["name"] for c in failed] == ["api:test"] and "web:test" not in _names(out)


def test_r4_a_branch_that_changes_two_components_runs_both_in_declared_order(mono, capsys):
    _branch(mono, {"apps/api/app.py": "x = 1\n", "apps/web/app.py": "y = 1\n"})
    code, out = _gate(capsys, mono)
    assert code == 0, out
    assert [n for n in _names(out) if ":" in n] == ["web:test", "web:lint", "api:test", "api:lint"]
    assert out["components"]["ran"] == ["web", "api"]


def test_r4_a_change_to_documentation_alone_runs_no_components_checks(mono, capsys):
    _branch(mono, {"README.md": "# changed\n", "docs/guide.md": "guide\n"})
    code, out = _gate(capsys, mono)
    assert code == 0, out
    assert [n for n in _names(out) if ":" in n] == []
    assert out["components"] == {"declared": ["web", "api"], "ran": [], "reasons": {}, "everything": None}
    capsys.readouterr()
    main(["gate", "HEAD", str(mono)])
    assert "  components: none of web, api ran its checks (the change touches none of them)\n" in capsys.readouterr().out


def test_r4_any_other_file_outside_the_components_runs_every_components_checks(mono, capsys):
    _branch(mono, {"shared.cfg": "two\n"})
    code, out = _gate(capsys, mono)
    assert code == 0, out
    assert [n for n in _names(out) if ":" in n] == ["web:test", "web:lint", "api:test", "api:lint"]
    assert out["components"]["everything"] == "shared.cfg"
    capsys.readouterr()
    main(["gate", "HEAD", str(mono)])
    assert ("  components: web, api ran their checks, every one, because shared.cfg is outside every component\n"
            in capsys.readouterr().out)


def test_r4_the_gate_trusts_the_integration_branchs_components_not_the_branchs(mono, capsys):
    """A branch can't drop a component's checks by taking it out of package.yaml: that edit is refused outright."""
    git(mono, "checkout", "-q", "-b", "claude/T-2.1-work")
    manifest = mono / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().split("components:")[0])
    (mono / "apps/api/ok.txt").write_text("broken\n")
    git(mono, "commit", "-qam", "no components [T-2.1]")
    code, out = _gate(capsys, mono)
    assert code == 12 and not out["passed"], out


def test_r4_a_package_without_components_reports_none(repo, capsys):  # noqa: F811
    git(repo, "checkout", "-q", "-b", "claude/T-2.1-work")
    (repo / "src/streak/store.py").write_text("def add():\n    return 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "store [T-2.1]")
    code, out = _gate(capsys, repo)
    assert "components" not in out and all(":" not in n for n in _names(out))


def test_r4_a_components_setup_runs_first_in_its_folder_and_its_failure_stops_the_gate(mono, capsys):
    git(mono, "checkout", "-q", "-b", "claude/T-2.1-work")
    git(mono, "mv", "apps/api/ok.txt", "apps/api/renamed.txt")  # api's setup wants ok.txt beside it
    git(mono, "commit", "-qm", "rename [T-2.1]")
    code, out = _gate(capsys, mono)
    assert code == 5 and out["reason"] == "check_failed", out
    assert out["message"].startswith("api:setup (") and out["message"].endswith(") failed")
    assert _names(out) == ["api:setup"]  # nothing else ran, and web's setup was never asked for


def test_r4_a_component_whose_folder_the_branch_removed_fails_the_gate(mono, capsys):
    git(mono, "checkout", "-q", "-b", "claude/T-2.1-work")
    git(mono, "rm", "-rq", "apps/api")
    git(mono, "commit", "-qm", "remove api [T-2.1]")
    code, out = _gate(capsys, mono)
    assert code == 5 and out["reason"] == "check_failed", out
    assert out["checks"][0]["exit_code"] == 127 and "apps/api/, which isn't a folder" in out["checks"][0]["output"]


def test_r4_the_held_out_stage_runs_no_component_check(mono, capsys):
    _branch(mono, {"apps/api/ok.txt": "broken\n"})
    code, out = _gate(capsys, mono, "--stage", "held-out")
    assert all(":" not in n for n in _names(out)), out


# --- the runner --------------------------------------------------------------------------------------------------

WHERE = py("import os; print(os.path.basename(os.getcwd())); raise SystemExit(3)")


def test_r4_a_check_with_a_folder_runs_there(tmp_path):
    (tmp_path / "apps/web").mkdir(parents=True)
    runner = judge.InPlace(None, tmp_path)
    inside = runner.run(Check("web:test", WHERE, "apps/web"))
    assert (inside["name"], inside["exit_code"], inside["passed"]) == ("web:test", 3, False)
    assert inside["output"].strip() == "web"
    at_root = runner.run(Check("test", WHERE))
    assert at_root["output"].strip() == tmp_path.name


def test_r4_a_components_setup_runs_in_its_folder_under_its_own_name(tmp_path):
    (tmp_path / "apps/web").mkdir(parents=True)
    runner = judge.InPlace(None, tmp_path)
    result = runner.setup(WHERE, name="web:setup", folder="apps/web")
    assert (result["name"], result["output"].strip()) == ("web:setup", "web")
    assert runner.setup(WHERE)["name"] == "setup" and runner.setup(WHERE)["output"].strip() == tmp_path.name


@pytest.mark.parametrize("make", ["nothing", "a file"])
def test_r4_a_check_whose_folder_is_not_in_the_tree_fails_and_says_so(tmp_path, make):
    if make == "a file":
        (tmp_path / "apps").mkdir()
        (tmp_path / "apps/web").write_text("not a folder\n")
    runner = judge.InPlace(None, tmp_path)
    passing = f"{json.dumps(sys.executable)} -c pass"
    for result in (runner.run(Check("web:test", passing, "apps/web")),
                   runner.setup(passing, name="web:setup", folder="apps/web")):
        assert result["passed"] is False and result["exit_code"] == 127 and result["command"] == passing
        assert result["output"] == (f"[its] {result['name']} runs in apps/web/, which isn't a folder in the tree being "
                                    "checked (package.yaml's components name it)")


def test_r4_its_done_runs_the_touched_components_checks_where_the_agent_works(mono, capsys):
    _branch(mono, {"apps/api/ok.txt": "broken\n", "apps/api/app.py": "x = 1\n"})
    code, out = run_json(capsys, "done", "T-2.1", str(mono), "--check")
    assert code == 5 and out["error"]["code"] == "check_failed", out
    failed = [c["name"] for c in out["error"]["checks"] if not c["passed"]]
    assert failed == ["api:test", "api:lint"]  # done runs every check, so the agent sees all that fail
    assert not any(c["name"].startswith("web:") for c in out["error"]["checks"])


class Box:
    """A sandbox that only records how it was asked to wrap a command."""
    state = "on"

    def __init__(self):
        self.asked: list[bool | None] = []

    def refusal(self):
        return None

    def wrap(self, hide, network=None):
        self.asked.append(network)
        return None


def test_r4_a_components_setup_has_the_network_and_its_checks_have_the_sandboxs_own(tmp_path):
    (tmp_path / "apps/web").mkdir(parents=True)
    box = Box()
    runner = judge.InPlace(None, tmp_path, box)
    passing = f"{json.dumps(sys.executable)} -c pass"
    assert runner.setup(command=passing, settings=None, hide=(), name="web:setup", folder="apps/web")["passed"]
    assert runner.run(Check("web:test", passing, "apps/web"))["passed"]
    assert box.asked == [True, None]  # setup installs dependencies; a check gets what gate.sandbox_network says
