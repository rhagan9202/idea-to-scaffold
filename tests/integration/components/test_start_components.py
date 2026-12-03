"""`its start --worktree` sets up the components an item names, each in its own folder (R2)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from idea_to_scaffold import claims as cl
from idea_to_scaffold.cli import main

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field

# A setup that leaves its mark where it ran: a lockfile, as a real install would.
LOCK = py("open('uv.lock', 'w').write('version = 1\\n')")
FAIL = py("import sys; print('no network'); sys.exit(3)")


def _mono(repo: Path, *, web: str | None = LOCK, api: str | None = LOCK, top: str | None = None,  # noqa: F811
          names: str = "web, api", folders: tuple[str, ...] = ("web", "api")) -> Path:
    """The scaffolded repository with two components on main, and T-2.1 naming `names`."""
    def entry(name: str, setup: str | None) -> str:
        line = f"      setup: {json.dumps(setup)}\n" if setup is not None else ""
        return f"  {name}:\n    path: apps/{name}\n    language: python\n    commands:\n{line}      test: \"true\"\n"
    manifest = repo / "docs/planning/package.yaml"
    text = manifest.read_text()
    if top is not None:
        start = text.index("setup: ")
        text = text[:start] + f"setup: {json.dumps(top)}" + text[text.index("\n", start):]
    manifest.write_text(text + "\ncomponents:\n" + entry("web", web) + entry("api", api))
    for name in folders:
        (repo / f"apps/{name}").mkdir(parents=True)
        (repo / f"apps/{name}/keep.txt").write_text("here\n")
    set_field(repo, "T-2.1", "Touches", "`apps/**`")
    set_field(repo, "T-2.1", "Components", names)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "components")
    return repo


def _start(capsys, repo: Path, *flags: str) -> tuple[int, dict, Path]:  # noqa: F811
    code, out = run_json(capsys, "start", "T-2.1", str(repo), "--worktree", *flags)
    return code, out, Path(out["claim"]["worktree"])


def test_r2_start_sets_up_each_named_component_in_its_folder(repo, capsys):  # noqa: F811
    code, out, wt = _start(capsys, _mono(repo))
    setup = out["setup"]
    assert code == 0 and setup["passed"], out
    assert [step["name"] for step in setup["steps"]] == ["setup", "web:setup", "api:setup"]
    assert all(step["passed"] for step in setup["steps"])
    assert (wt / "apps/web/uv.lock").is_file() and (wt / "apps/api/uv.lock").is_file()
    assert setup["lockfiles"] == ["apps/api/uv.lock", "apps/web/uv.lock"]
    assert cl.uncommitted(wt, "T-2.1") == []  # the gate lets setup's own lockfiles through


def test_r2_start_leaves_a_component_the_item_doesnt_name_alone(repo, capsys):  # noqa: F811
    code, out, wt = _start(capsys, _mono(repo, names="api"))
    assert code == 0 and [step["name"] for step in out["setup"]["steps"]] == ["setup", "api:setup"]
    assert (wt / "apps/api/uv.lock").is_file() and not (wt / "apps/web/uv.lock").exists()


def test_r2_a_component_without_a_setup_command_isnt_run(repo, capsys):  # noqa: F811
    code, out, wt = _start(capsys, _mono(repo, web=None, api="true", top="true"))
    assert code == 0 and out["setup"] is None


def test_r2_only_the_components_setups_run_when_the_package_has_none_of_its_own(repo, capsys):  # noqa: F811
    code, out, wt = _start(capsys, _mono(repo, top="true"))
    assert code == 0 and out["setup"]["passed"]
    assert [step["name"] for step in out["setup"]["steps"]] == ["web:setup", "api:setup"]
    assert out["setup"]["command"] == LOCK


def test_r2_one_components_failed_setup_is_reported_and_the_others_still_run(repo, capsys):  # noqa: F811
    code, out, wt = _start(capsys, _mono(repo, web=FAIL))
    setup = out["setup"]
    assert code == 0 and wt.is_dir()  # the claim is kept, as for a failed top-level setup
    assert not setup["passed"] and setup["exit_code"] == 3 and setup["command"] == FAIL
    assert "no network" in setup["output"]
    assert [(step["name"], step["passed"]) for step in setup["steps"]] == [
        ("setup", True), ("web:setup", False), ("api:setup", True)]
    assert setup["lockfiles"] == ["apps/api/uv.lock"]


def test_r2_a_component_whose_folder_isnt_in_the_worktree_fails_and_says_so(repo, capsys):  # noqa: F811
    code, out, wt = _start(capsys, _mono(repo, folders=("api",)))
    steps = {step["name"]: step for step in out["setup"]["steps"]}
    assert code == 0 and not out["setup"]["passed"] and not steps["web:setup"]["passed"]
    assert "apps/web/" in steps["web:setup"]["output"] and steps["api:setup"]["passed"]


def test_r2_no_setup_skips_the_components_too(repo, capsys):  # noqa: F811
    code, out, wt = _start(capsys, _mono(repo), "--no-setup")
    assert code == 0 and out["setup"] is None and not (wt / "apps/web/uv.lock").exists()


def test_r2_start_says_what_it_ran_and_where(repo, capsys):  # noqa: F811
    _mono(repo)
    capsys.readouterr()
    assert main(["start", "T-2.1", str(repo), "--worktree"]) == 0
    said = capsys.readouterr().out
    assert "  ran setup in the worktree: " in said
    assert f"  ran web:setup in apps/web/: {LOCK}" in said and f"  ran api:setup in apps/api/: {LOCK}" in said
    assert "it wrote apps/api/uv.lock, apps/web/uv.lock, which done lets through" in said


def test_r2_start_warns_about_the_component_whose_setup_failed(repo, capsys):  # noqa: F811
    _mono(repo, web=FAIL)
    capsys.readouterr()
    assert main(["start", "T-2.1", str(repo), "--worktree"]) == 0
    said = capsys.readouterr().out
    assert f"  warning: web:setup failed in apps/web/ (exit 3): {FAIL}" in said and "    no network" in said
    assert f"  ran api:setup in apps/api/: {LOCK}" in said


@pytest.mark.parametrize("flags", [(), ("--no-setup",)])
def test_r2_a_package_without_components_reports_its_setup_as_before(repo, capsys, flags):  # noqa: F811
    code, out = run_json(capsys, "start", "T-2.1", str(repo), "--worktree", *flags)
    setup = out["setup"]
    assert code == 0 and (setup is None if flags else setup["passed"] and setup["name"] == "setup"
                          and [step["name"] for step in setup["steps"]] == ["setup"] and setup["lockfiles"] == [])


def test_r2_a_failed_setups_last_five_lines_are_shown(repo, capsys):  # noqa: F811
    noisy = py("import sys; print('\\n'.join(f'line {n}' for n in range(1, 8))); sys.exit(3)")
    _mono(repo, web=noisy)
    capsys.readouterr()
    assert main(["start", "T-2.1", str(repo), "--worktree"]) == 0
    said = capsys.readouterr().out
    assert "    line 3\n    line 4\n    line 5\n    line 6\n    line 7\n" in said and "line 2" not in said


def test_r2_start_says_nothing_about_lockfiles_when_setup_wrote_none_or_didnt_run(repo, capsys):  # noqa: F811
    quiet = py("print(0)")
    _mono(repo, web=quiet, api=quiet)
    capsys.readouterr()
    assert main(["start", "T-2.1", str(repo), "--worktree"]) == 0
    said = capsys.readouterr().out
    assert "  ran web:setup in apps/web/: " in said and "it wrote" not in said
    assert main(["start", "T-2.2", str(repo), "--worktree", "--no-setup"]) == 0
    said = capsys.readouterr().out
    assert "ran " not in said and "it wrote" not in said and "start an agent on it:" in said
