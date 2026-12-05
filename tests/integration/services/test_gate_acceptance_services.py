"""A run that runs no held-out test doesn't start the services only those tests use (R19,
`gate.services.acceptance`): `its done` never does, and land and gate do only when an item has held-out tests.
Docker's part is played here."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

from idea_to_scaffold import gate, pipeline, scaffold
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import Package

from ...test_landing import git_identity, remote, repo  # noqa: F401 - fixtures
from ...test_loop import manifest, stored
from ...test_parallel import git, run_json
from ...test_vendor import vendor_branch
from .test_gate_services import WORK, _branch, _gate, docker, seen, served  # noqa: F401 - fixtures

UP_DB = ["up", "-d", "--wait", "--wait-timeout", "300", "db"]
UP_BOTH = ["up", "-d", "--wait", "--wait-timeout", "300", "db", "browser"]


def _services(root: Path, text: str) -> None:
    """Replace `gate.services` on main."""
    path = root / "docs/planning/package.yaml"
    before = path.read_text()
    assert "  services:\n    start: [db]\n" in before
    path.write_text(before.replace("  services:\n    start: [db]\n", text, 1))
    git(root, "commit", "-qam", "which services the held-out tests use")


@pytest.fixture
def both(served: Path) -> Path:  # noqa: F811
    """`served`, starting a database and a browser, the browser for the held-out tests only."""
    _services(served, "  services:\n    start: [db, browser]\n    acceptance: [browser]\n")
    return served


def test_r19_its_done_starts_the_database_and_not_the_browser(both, docker, seen, capsys):  # noqa: F811
    _branch(both, WORK)
    code, out = run_json(capsys, "done", "T-2.1", str(both))
    assert code == 0, out
    assert docker.commands[0] == UP_DB and [c[0] for c in docker.commands] == ["up", "ps", "down"]
    assert docker.ran[0][2]["DB_PORT"] == "0" and "BROWSER_PORT" not in docker.ran[0][2]
    assert seen.read_text() == "127.0.0.1:32768"  # the checks still find the database


def test_r19_a_gate_run_with_no_held_out_test_to_run_leaves_the_browser_off(both, docker, capsys):  # noqa: F811
    _branch(both, WORK)
    code, out = _gate(capsys, both)
    assert code == 0 and out["passed"], out
    assert docker.commands[0] == UP_DB
    assert out["services"] == [{"service": "db", "port": 32768}]
    assert "acceptance" not in [c["name"] for c in out["checks"]]


def test_r19_without_the_setting_every_run_starts_every_service_as_before(served, docker, capsys):  # noqa: F811
    _services(served, "  services:\n    start: [db, browser]\n")
    _branch(served, WORK)
    assert run_json(capsys, "done", "T-2.1", str(served))[0] == 0
    assert docker.commands[0] == UP_BOTH


def test_r19_services_that_are_all_for_the_held_out_tests_mean_its_done_calls_docker_for_nothing(served, docker,  # noqa: F811
                                                                                              capsys):
    _services(served, "  services:\n    start: [browser]\n    acceptance: [browser]\n")
    _branch(served, WORK)
    code, out = run_json(capsys, "done", "T-2.1", str(served))
    assert code == 0, out
    assert docker.ran == [] and "services" not in out


def test_r19_a_migration_still_runs_on_the_database_its_done_starts(both, docker, capsys):  # noqa: F811
    path = both / "docs/planning/package.yaml"
    command = json.dumps(f'"{sys.executable}" -c "print(1)"')
    path.write_text(path.read_text().replace("    acceptance: [browser]\n",
                                             f"    acceptance: [browser]\n    migrate: {command}\n", 1))
    git(both, "commit", "-qam", "migrate")
    _branch(both, WORK)
    code, out = run_json(capsys, "done", "T-2.1", str(both))
    assert code == 0, out
    assert docker.commands[0] == UP_DB and out["checks"][0]["name"] == "migrate"


def test_r19_a_caller_that_doesnt_say_gets_every_service(both, docker):  # noqa: F811
    """`its land` starts them again to see whether a failing check fails on main too, and that check can be the
    held-out one: unless a caller says no held-out test runs, the browser is started."""
    pkg = Package.load(both)
    policy = gate.Policy.of(pkg.manifest, "main")
    with pipeline.started_services(pkg, policy, both, None, True) as started:
        assert [port.service for port in started] == ["browser", "db"]
    assert docker.commands[0] == UP_BOTH
    with pipeline.started_services(pkg, policy, both, None, True, None, None, False) as started:
        assert [port.service for port in started] == ["db"]
    assert docker.commands[3] == UP_DB


# --- with held-out tests -------------------------------------------------------------------------------------------

HELD_OUT = "import os\n\ndef test_the_browser_is_there():\n    assert os.environ['BROWSER_PORT'] == '32769'\n"


@pytest.fixture
def held(repo: Path, remote: Path, capsys) -> Path:  # noqa: F811
    """`repo` with both services, the browser for the held-out tests only, and a held-out test for T-2.1 that
    needs the browser's port."""
    (repo / "compose.yaml").write_text("services:\n  db:\n    image: postgres\n  browser:\n    image: chromium\n")
    git(repo, "add", "-A")
    command = f"'{sys.executable}' -m pytest -q {{held_out}}"
    manifest(repo, acceptance=command, acceptance_run="black-box",
             services={"start": ["db", "browser"], "acceptance": ["browser"]})
    git(repo, "push", "-q", "origin", "main")
    stored(repo, capsys, {"T-2.1/test_browser_held_out.py": HELD_OUT})
    return repo


@pytest.mark.skipif(sys.platform == "win32", reason="the acceptance command is quoted for a POSIX shell")
def test_r19_land_starts_the_browser_too_when_the_item_has_held_out_tests(held, remote, docker, tmp_path, capsys):  # noqa: F811
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": "x = 1\n"}, message="feat: store [T-2.1]")
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(held))[0] == 0
    code, out = run_json(capsys, "land", "--dir", str(held))
    assert code == 0 and out["landed"], out
    assert UP_BOTH in docker.commands and UP_DB not in docker.commands
    checks = {c["name"]: c for c in out["landed"][0]["checks"]}
    assert checks["acceptance"]["passed"] and checks["acceptance"]["results"]["tests"] == 1


@pytest.mark.skipif(sys.platform == "win32", reason="the acceptance command is quoted for a POSIX shell")
def test_r19_its_done_on_that_item_still_leaves_the_browser_off(held, docker, capsys):  # noqa: F811
    git(held, "checkout", "-q", "-b", "claude/T-2.1-work")
    (held / "src/streak/store.py").write_text("x = 1\n")
    git(held, "add", "-A")
    git(held, "commit", "-qm", "work [T-2.1]")
    code, out = run_json(capsys, "done", "T-2.1", str(held))
    assert code == 0, out
    assert docker.commands[0] == UP_DB and UP_BOTH not in docker.commands


# --- validate and scaffold ------------------------------------------------------------------------------------------

def _validate(capsys, plan: Path, gate: str) -> tuple[int, dict]:
    path = plan / "package.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n" + gate, encoding="utf-8")
    capsys.readouterr()
    code = main(["validate", str(plan), "--json"])
    return code, json.loads(capsys.readouterr().out)


def test_r19_validate_accepts_the_setting(plan, capsys):
    code, report = _validate(capsys, plan, "gate:\n  services:\n    start: [db, browser]\n    acceptance: [browser]\n")
    assert code == 0 and not [e for e in report["errors"] if "services" in e]


@pytest.mark.parametrize(("gate", "problem"), [
    ("gate:\n  services:\n    start: [db]\n    acceptance: [browser]\n",
     "package.yaml: gate.services.acceptance: 'browser' isn't one of gate.services.start"),
    ("gate:\n  services:\n    start: [db]\n    acceptance: db\n",
     "package.yaml: gate.services.acceptance must be a list of service names, not str"),
    ("gate:\n  services:\n    start: [db]\n    acceptance: [db, db]\n",
     "package.yaml: gate.services.acceptance names db twice"),
])
def test_r19_validate_fails_on_a_setting_that_isnt_well_formed(plan, capsys, gate, problem):
    code, report = _validate(capsys, plan, gate)
    assert code != 0 and problem in report["errors"]


def test_r19_a_new_scaffold_of_components_keeps_the_browser_for_the_held_out_tests():
    written = yaml.safe_load("gate:\n" + scaffold.SERVICES_BLOCK)["gate"]["services"]
    assert written == {"compose": "compose.yaml", "start": ["db", "browser"], "acceptance": ["browser"]}
