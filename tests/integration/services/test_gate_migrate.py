"""Each gate run migrates the empty database it started before any check runs (R13). Docker's part is played here;
`test_gate_migrate_real.py` shows the database really is empty each time."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from idea_to_scaffold.cli import main

from ...test_landing import git_identity, py, repo, work_on  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field
from .test_gate_services import WORK, _branch, _gate, docker, seen, served  # noqa: F401 - fixtures

# Each command adds a line to a log the test names: who ran, where, and where it was told the database is.
LOG = ("import os, pathlib; f = pathlib.Path({log!r}); f.write_text((f.read_text() if f.exists() else '') + "
       "'{who} in ' + pathlib.Path.cwd().name + ' with ' + os.environ.get('DB_PORT', '-') + chr(10))")


@pytest.fixture
def log(tmp_path: Path) -> Path:
    return tmp_path / "ran.log"


def _set(root: Path, old: str, new: str, message: str) -> None:
    manifest = root / "docs/planning/package.yaml"
    text = manifest.read_text()
    assert old in text, old
    manifest.write_text(text.replace(old, new, 1))
    git(root, "commit", "-qam", message)


def _migrating(root: Path, log: Path, migrate: str, seen_file: Path) -> Path:
    """`served`, with a migration and a test command that each write to `log`."""
    from .test_gate_services import SEES
    _set(root, "    start: [db]\n", f"    start: [db]\n    migrate: {migrate}\n", "a migration")
    _set(root, json.dumps(py(SEES.format(seen=str(seen_file)))), json.dumps(py(LOG.format(log=str(log), who="test"))),
         "a test that logs")
    return root


@pytest.fixture
def migrating(served: Path, log: Path, seen: Path) -> Path:  # noqa: F811
    return _migrating(served, log, json.dumps(py(LOG.format(log=str(log), who="migrate"))), seen)


def _ran(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


# --- it runs, first -----------------------------------------------------------------------------------------------------

def test_r13_the_gate_migrates_the_database_after_it_starts_and_before_any_check(migrating, docker, log, capsys):  # noqa: F811
    _branch(migrating, WORK)
    code, out = _gate(capsys, migrating)
    assert code == 0 and out["passed"], out
    names = [c["name"] for c in out["checks"]]
    assert names[0] == "migrate" and names.index("test") > 0 and all(c["passed"] for c in out["checks"])
    ran = _ran(log)
    assert [line.split(" in ")[0] for line in ran] == ["migrate", "test"]
    assert all(line.endswith(" with 32768") for line in ran)  # both were told where the database is
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]


def test_r13_the_text_output_lists_the_migration_as_a_check(migrating, docker, capsys):  # noqa: F811
    _branch(migrating, WORK)
    capsys.readouterr()
    assert main(["gate", "HEAD", str(migrating)]) == 0
    text = capsys.readouterr().out
    assert text.index("  ok: migrate: ") < text.index("  ok: test: ")


def test_r13_its_done_migrates_too(migrating, docker, log, capsys):  # noqa: F811
    _branch(migrating, WORK)
    code, out = run_json(capsys, "done", "T-2.1", str(migrating))
    assert code == 0, out
    assert [line.split(" in ")[0] for line in _ran(log)] == ["migrate", "test"]


def test_r13_the_migration_runs_in_the_folder_it_names(served, docker, log, seen, capsys):  # noqa: F811
    (served / "apps/api").mkdir(parents=True)
    (served / "apps/api/keep.txt").write_text("x\n")
    git(served, "add", "-A")
    git(served, "commit", "-qm", "an api folder")
    command = json.dumps(py(LOG.format(log=str(log), who="migrate")))
    _migrating(served, log, f"{{command: {command}, folder: apps/api}}", seen)
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 0, out
    assert _ran(log)[0] == "migrate in api with 32768" and not _ran(log)[1].startswith("test in api")


def test_r13_a_package_with_services_and_no_migration_runs_none(served, docker, capsys):  # noqa: F811
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 0 and "migrate" not in [c["name"] for c in out["checks"]]


# --- when it fails --------------------------------------------------------------------------------------------------------

def test_r13_a_migration_that_fails_fails_the_gate_and_no_check_runs_on_a_database_without_a_schema(
        served, docker, log, seen, capsys):  # noqa: F811
    _migrating(served, log, json.dumps(py("import sys; print('relation missing'); sys.exit(4)")), seen)
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 5 and not out["passed"] and out["reason"] == "check_failed" and out["message"] == "migrate failed", out
    assert [c["name"] for c in out["checks"]] == ["migrate"] and out["checks"][0]["exit_code"] == 4
    assert "relation missing" in out["checks"][0]["output"]
    assert _ran(log) == []  # the test never ran
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]  # and the containers are still removed


def test_r13_a_migration_whose_folder_isnt_in_the_tree_fails_and_says_which_folder(served, docker, log, seen, capsys):  # noqa: F811
    _migrating(served, log, "{command: make migrate, folder: apps/nowhere}", seen)
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 5 and [c["name"] for c in out["checks"]] == ["migrate"], out
    assert "migrate runs in apps/nowhere/, which isn't a folder in the tree being checked" in out["checks"][0]["output"]
    assert _ran(log) == []


def test_r13_when_the_containers_dont_start_nothing_migrates(migrating, docker, log, capsys):  # noqa: F811
    docker.answers["up"] = FileNotFoundError("docker")
    _branch(migrating, WORK)
    code, out = _gate(capsys, migrating)
    assert code == 5 and [c["name"] for c in out["checks"]] == ["services"] and _ran(log) == []


def test_r13_a_migration_that_changes_the_tree_is_caught_like_any_check(served, docker, log, seen, capsys):  # noqa: F811
    _migrating(served, log, json.dumps(py("import pathlib; pathlib.Path('README.md').write_text('rewritten')")), seen)
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    found = [f for f in out["findings"] + out["warnings"] if f["kind"] == "tree_changed_by_check"]
    assert len(found) == 1 and "migrate" in found[0]["message"] and "README.md" in found[0]["message"], out


# --- the component the migration belongs to is set up first ---------------------------------------------------------

def _with_components(root: Path, log: Path) -> None:
    """Two components; api's setup leaves a marker its migration needs, and the item may change either."""
    setup = py(LOG.format(log=str(log), who="setup") + "; pathlib.Path('installed.txt').write_text('yes')")
    components = ("\ncomponents:\n"
                  f"  web:\n    path: apps/web\n    language: python\n    commands:\n      test: {json.dumps(py('pass'))}\n"
                  f"  api:\n    path: apps/api\n    language: python\n    commands:\n"
                  f"      setup: {json.dumps(setup)}\n      test: {json.dumps(py('pass'))}\n")
    manifest = root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text() + components)
    for name in ("web", "api"):
        (root / f"apps/{name}").mkdir(parents=True)
        (root / f"apps/{name}/keep.txt").write_text("x\n")
    (root / ".gitignore").write_text((root / ".gitignore").read_text() + "\ninstalled.txt\n"
                                     if (root / ".gitignore").exists() else "installed.txt\n")
    set_field(root, "T-2.1", "Touches", "`src/**`, `apps/**`")
    set_field(root, "T-2.1", "Components", "web, api")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "components")


NEEDS_SETUP = ("import pathlib, sys; ok = pathlib.Path('installed.txt').is_file(); "
               "f = pathlib.Path({log!r}); f.write_text((f.read_text() if f.exists() else '') + 'migrate' + chr(10)); "
               "sys.exit(0 if ok else 9)")


def test_r13_the_component_the_migration_runs_in_is_set_up_even_when_the_change_doesnt_touch_it(
        served, docker, log, seen, capsys):  # noqa: F811
    _with_components(served, log)
    command = json.dumps(py(NEEDS_SETUP.format(log=str(log))))
    _migrating(served, log, f"{{command: {command}, folder: apps/api}}", seen)
    _branch(served, {"apps/web/page.py": "x = 1\n"})  # only web changes: api's checks don't run, its setup still must
    code, out = _gate(capsys, served)
    assert code == 0 and out["passed"], out
    assert out["components"]["ran"] == ["web"]
    assert [line.split(" in ")[0] for line in _ran(log)][:2] == ["setup", "migrate"]
    assert [c["name"] for c in out["checks"]][0] == "migrate"


def test_r13_and_is_set_up_once_when_the_change_touches_it_too(served, docker, log, seen, capsys):  # noqa: F811
    _with_components(served, log)
    command = json.dumps(py(NEEDS_SETUP.format(log=str(log))))
    _migrating(served, log, f"{{command: {command}, folder: apps/api}}", seen)
    _branch(served, {"apps/api/app.py": "x = 1\n"})
    code, out = _gate(capsys, served)
    assert code == 0 and out["passed"], out
    assert [line.split(" in ")[0] for line in _ran(log)].count("setup") == 1


# --- its land ---------------------------------------------------------------------------------------------------------

def _finish(root: Path, capsys) -> None:
    _, started = run_json(capsys, "start", "T-2.1", str(root), "--worktree")
    work_on(Path(started["claim"]["worktree"]), "T-2.1", "src/streak/store.py", "x = 1\n")


def test_r13_land_migrates_before_the_merges_checks(migrating, docker, log, capsys):  # noqa: F811
    _finish(migrating, capsys)
    code, out = run_json(capsys, "land", "--dir", str(migrating))
    assert code == 0 and [x["id"] for x in out["landed"]] == ["T-2.1"], out
    assert [line.split(" in ")[0] for line in _ran(log)] == ["migrate", "test"]


def test_r13_land_migrates_again_for_main_when_it_checks_whether_a_failure_is_mains_own(migrating, docker, log, capsys):  # noqa: F811
    _finish(migrating, capsys)
    _set(migrating, json.dumps(py("print(2)")), json.dumps(py("raise SystemExit(3)")), "a lint that fails")
    code, out = run_json(capsys, "land", "--dir", str(migrating), "--accept-base")
    assert code == 7 and out["skipped"][0]["reason"] == "base_failing", out
    assert [line.split(" in ")[0] for line in _ran(log)] == ["migrate", "test", "migrate"]  # the merge, then main


def test_r13_when_main_cant_be_migrated_land_blames_the_merge_not_main(served, docker, log, seen, tmp_path, capsys):  # noqa: F811
    once = tmp_path / "once"
    command = py(f"import pathlib, sys; p = pathlib.Path({str(once)!r}); again = p.exists(); p.write_text('x'); "
                 "sys.exit(6 if again else 0)")
    _migrating(served, log, json.dumps(command), seen)  # it migrates for the merge, and fails the second time
    _finish(served, capsys)
    _set(served, json.dumps(py("print(2)")), json.dumps(py("raise SystemExit(3)")), "a lint that fails")
    code, out = run_json(capsys, "land", "--dir", str(served), "--accept-base")
    assert code == 7 and out["skipped"][0]["reason"] == "check_failed", out
    assert "lint failed on the merged result" in out["skipped"][0]["message"]
