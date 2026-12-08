"""The gate starts the containers `gate.services` names around its checks, tells the checks where they are, and
removes them afterwards (R12). When they don't start, the gate fails and says why (R14). Docker's part is played
here; `test_gate_services_real.py` runs the same gate against real containers."""
from __future__ import annotations

import functools
import json
import subprocess
from pathlib import Path

import pytest

from idea_to_scaffold import gate, pipeline, services
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import Package

from ...test_landing import git_identity, py, repo, work_on  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field, waive
from ...unit.services.test_services import NOT_RUNNING, UNHEALTHY, Docker

# The database's image is built here, so that the one service these tests start (db) has a folder to protect.
COMPOSE = "services:\n  db:\n    build: ./containers/db\n  browser:\n    build: ./containers/browser\n"
# The test command writes down where it was told the database is, in a file the test names.
SEES = "import os, pathlib; pathlib.Path({seen!r}).write_text(os.environ.get('DB_HOST', '-') + ':' + os.environ.get('DB_PORT', '-'))"


@pytest.fixture
def docker(monkeypatch) -> Docker:
    played = Docker()
    monkeypatch.setattr(pipeline.services, "Compose", functools.partial(services.Compose, run=played))
    return played


@pytest.fixture
def seen(tmp_path: Path) -> Path:
    return tmp_path / "seen.txt"


@pytest.fixture
def served(repo: Path, seen: Path) -> Path:  # noqa: F811
    """The Streak repository with a compose file and `gate.services` on main, and T-2.1 free to change files."""
    manifest = repo / "docs/planning/package.yaml"
    text = manifest.read_text()
    assert "\ngate:\n" in text
    text = text.replace("\ngate:\n", "\ngate:\n  services:\n    start: [db]\n", 1)
    old = json.dumps(py("print(1)"))
    assert old in text
    manifest.write_text(text.replace(old, json.dumps(py(SEES.format(seen=str(seen))))))
    (repo / "compose.yaml").write_text(COMPOSE)
    for name in ("db", "browser"):
        (repo / "containers" / name).mkdir(parents=True)
        (repo / "containers" / name / "Dockerfile").write_text("FROM scratch\n")
    set_field(repo, "T-2.1", "Touches", "`src/**`, `compose.yaml`, `containers/**`, `deploy/**`")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "containers for the gate")
    return repo


def _branch(root: Path, files: dict[str, str | None]) -> None:
    git(root, "checkout", "-q", "-b", "claude/T-2.1-work")
    for rel, text in files.items():
        if text is None:
            (root / rel).unlink()
            continue
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "work [T-2.1]")


def _gate(capsys, root: Path, *flags: str) -> tuple[int, dict]:
    return run_json(capsys, "gate", "HEAD", str(root), *flags)


WORK = {"src/streak/store.py": "x = 1\n"}


# --- a run that works ---------------------------------------------------------------------------------------------

def test_r12_the_gate_starts_the_containers_before_its_checks_and_removes_them_after(served, docker, seen, capsys):
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 0 and out["passed"], out
    assert docker.commands == [["up", "-d", "--wait", "--wait-timeout", "300", "db"], ["ps", "--format", "json"],
                               ["down", "--volumes", "--remove-orphans", "--timeout", "5"]]
    assert out["services"] == [{"service": "db", "port": 32768}]
    assert not [w for w in out["warnings"] if w["kind"] == "services_left_behind"]  # they were removed
    assert seen.read_text() == "127.0.0.1:32768"  # the check ran between the two, and was told where the database is


def test_r12_the_containers_come_from_the_tree_being_checked_under_a_name_of_the_runs_own(served, docker, capsys):
    _branch(served, WORK)
    assert _gate(capsys, served)[0] == 0
    first = docker.ran[0]
    assert _gate(capsys, served)[0] == 0
    second = docker.ran[3]
    for argv, cwd, env, _ in (first, second):
        assert argv[:4] == ["docker", "compose", "-f", "compose.yaml"] and argv[4] == "-p"
        assert argv[5].startswith("its-streak-") and len(argv[5]) == len("its-streak-") + 8
        assert cwd.resolve() != served.resolve()  # the throwaway worktree of the merge, not the lead's checkout
        assert env["DB_PORT"] == "0"  # any free port: two runs never want the same one
    assert first[0][5] != second[0][5]
    assert {argv[5] for argv, *_ in docker.ran[:3]} == {first[0][5]}  # up, ps and down name the same project


def test_r12_its_done_starts_them_too_from_the_checkout_itself(served, docker, seen, capsys):
    _branch(served, WORK)
    code, out = run_json(capsys, "done", "T-2.1", str(served))
    assert code == 0, out
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"] and docker.ran[0][1].resolve() == served.resolve()
    assert seen.read_text() == "127.0.0.1:32768"


def _finish(root: Path, capsys) -> None:
    """An agent's whole turn on T-2.1 in a worktree of its own, ready for the lead to land."""
    _, started = run_json(capsys, "start", "T-2.1", str(root), "--worktree")
    work_on(Path(started["claim"]["worktree"]), "T-2.1", "src/streak/store.py", "x = 1\n")


def test_r12_its_land_starts_them_and_the_merge_lands(served, docker, seen, capsys):
    _finish(served, capsys)
    assert docker.ran == [] and not seen.exists()  # its done --no-verify ran no check, so it started nothing
    code, out = run_json(capsys, "land", "--dir", str(served))
    assert code == 0 and [x["id"] for x in out["landed"]] == ["T-2.1"], out
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]
    assert seen.read_text() == "127.0.0.1:32768" and (served / "src/streak/store.py").read_text() == "x = 1\n"


def _failing_lint(root: Path) -> None:
    manifest = root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace(json.dumps(py("print(2)")), json.dumps(py("raise SystemExit(3)"))))
    git(root, "commit", "-qam", "a lint that fails")


def test_r12_land_starts_them_again_to_see_whether_a_failing_check_fails_on_main_too(served, docker, capsys):
    _finish(served, capsys)
    _failing_lint(served)  # main breaks after the item was done: the merge fails, and so does main without it
    code, out = run_json(capsys, "land", "--dir", str(served), "--accept-base")
    assert code == 7 and out["skipped"][0]["reason"] == "base_failing", out
    assert [c[0] for c in docker.commands] == ["up", "ps", "down", "up", "ps", "down"]
    projects = [argv[5] for argv, *_ in docker.ran]
    assert projects[0] == projects[2] != projects[3] == projects[5]  # each run has containers of its own


def test_r12_when_they_dont_start_for_main_land_blames_the_merge_not_main(served, docker, capsys):
    _finish(served, capsys)
    _failing_lint(served)
    answers = iter([(0, ""), FileNotFoundError("docker")])  # they start for the merge, then Docker is gone

    class Once:
        def __iter__(self):  # Docker's `(code, output)` answer, a different one each time `up` runs
            answer = next(answers)
            if isinstance(answer, BaseException):
                raise answer
            return iter(answer)
    docker.answers["up"] = Once()
    code, out = run_json(capsys, "land", "--dir", str(served), "--accept-base")
    assert code == 7 and out["skipped"][0]["reason"] == "check_failed", out
    assert "lint failed on the merged result" in out["skipped"][0]["message"]


def test_r12_a_package_that_names_no_containers_starts_none(repo, docker, capsys):  # noqa: F811
    set_field(repo, "T-2.1", "Touches", "`src/**`")
    _branch(repo, WORK)
    code, out = _gate(capsys, repo)
    assert code == 0 and docker.ran == [] and "services" not in out
    capsys.readouterr()
    assert main(["gate", "HEAD", str(repo)]) == 0 and "containers:" not in capsys.readouterr().out


def test_r12_the_text_output_says_which_containers_ran(served, docker, capsys):
    _branch(served, WORK)
    capsys.readouterr()
    assert main(["gate", "HEAD", str(served)]) == 0
    text = capsys.readouterr().out
    assert "  containers: db started for the checks, removed after\n  ok: test: " in text


# --- a start that doesn't work (R14) -------------------------------------------------------------------------------

@pytest.mark.parametrize(("answer", "kind", "says", "after"), [
    (FileNotFoundError("docker"), "docker_missing", "Docker isn't installed (`docker` isn't on PATH)", []),
    ((1, NOT_RUNNING), "docker_not_running", "Docker isn't running (start Docker, then run this again)", []),
    ((1, UNHEALTHY), "unhealthy", "container its-x-db-1 is unhealthy", ["down"]),
    (subprocess.TimeoutExpired("docker", 330), "timeout", "they weren't healthy within 300 seconds", ["down"]),
])
def test_r14_when_the_containers_dont_start_the_gate_fails_and_says_why(served, docker, seen, capsys, answer, kind,
                                                                      says, after):
    docker.answers["up"] = answer
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 5 and not out["passed"] and out["reason"] == "check_failed", out
    assert out["message"] == "services failed" and [c["name"] for c in out["checks"]] == ["services"]
    check = out["checks"][0]
    assert check["kind"] == kind and not check["passed"]
    assert check["output"] == f"[its] the gate's containers didn't start: {says}; the checks that need them were not run"
    assert not seen.exists()  # no check ran: none was skipped quietly either, the gate failed
    assert [c[0] for c in docker.commands] == ["up", *after]  # what Docker created is removed; nothing, when nothing


def test_r14_the_failure_is_printed_for_a_person_too(served, docker, capsys):
    docker.answers["up"] = FileNotFoundError("docker")
    _branch(served, WORK)
    capsys.readouterr()
    assert main(["gate", "HEAD", str(served)]) == 5
    text = "".join(capsys.readouterr())
    assert "services" in text and "Docker isn't installed (`docker` isn't on PATH)" in text


def test_r14_a_missing_compose_file_on_the_integration_branch_fails_before_docker_is_called(served, docker, capsys):
    git(served, "rm", "-q", "compose.yaml")
    git(served, "commit", "-qm", "no compose file")
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 5 and out["checks"][0]["kind"] == "compose_invalid", out
    assert "the compose file compose.yaml isn't there" in out["checks"][0]["output"] and docker.ran == []


# --- teardown, whatever happens ---------------------------------------------------------------------------------------

def test_r12_the_containers_are_removed_when_a_check_fails(served, docker, capsys):
    _failing_lint(served)
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 5 and out["reason"] == "check_failed" and [c["name"] for c in out["checks"]][-1] == "lint", out
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]


def test_r12_the_containers_are_removed_when_the_gate_itself_breaks(served, docker):
    pkg = Package.load(served)
    inspection = gate.Inspection(policy=gate.Policy.of(pkg.manifest, "main"))
    before = inspection.policy.run
    with pytest.raises(RuntimeError, match="the judge broke"), \
            pipeline.started_services(pkg, inspection.policy, served, None, True, inspection):
        raise RuntimeError("the judge broke")
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"] and inspection.policy.run is before


def test_r12_containers_docker_couldnt_remove_are_a_warning_that_names_them(served, docker, capsys):
    docker.answers["down"] = (1, "error while removing network: has active endpoints")
    _branch(served, WORK)
    code, out = _gate(capsys, served)
    assert code == 0 and out["passed"], out
    left = [f for f in out["warnings"] if f["kind"] == "services_left_behind"]
    project = docker.ran[0][0][5]
    assert len(left) == 1 and left[0]["mode"] == "warn"
    assert left[0]["message"] == (f"the gate's containers ({project}) may still be running: error while removing "
                                  f"network: has active endpoints. Remove them with `docker compose -p {project} down "
                                  "--volumes`")


def test_r12_the_checks_settings_are_as_they_were_once_the_containers_are_gone(served, docker):
    pkg = Package.load(served)
    inspection = gate.Inspection(policy=gate.Policy.of(pkg.manifest, "main"))
    before = inspection.policy.run
    with pipeline.started_services(pkg, inspection.policy, served, None, True, inspection) as started:
        assert [p.service for p in started] == ["browser", "db"][1:]
        assert inspection.policy.run.values[:2] == (("DB_HOST", "127.0.0.1"), ("DB_PORT", "32768"))
        assert inspection.policy.run.env == before.env and inspection.policy.run.timeout == before.timeout
    assert inspection.policy.run is before and docker.commands[-1][0] == "down"


def test_r12_no_check_to_run_means_no_containers(served, docker):
    pkg = Package.load(served)
    inspection = gate.Inspection(policy=gate.Policy.of(pkg.manifest, "main"))
    with pipeline.started_services(pkg, inspection.policy, served, None, False, inspection) as started:
        assert started is None
    assert docker.ran == [] and inspection.findings == []


def test_r12_variables_the_gate_already_sets_are_kept_beside_the_containers(served, docker):
    import dataclasses
    pkg = Package.load(served)
    inspection = gate.Inspection(policy=gate.Policy.of(pkg.manifest, "main"))
    inspection.policy.run = dataclasses.replace(inspection.policy.run, values=(("KEPT", "1"),))
    with pipeline.started_services(pkg, inspection.policy, served, None, True, inspection):
        assert inspection.policy.run.values[:3] == (("KEPT", "1"), ("DB_HOST", "127.0.0.1"), ("DB_PORT", "32768"))


# --- a branch can't change what the containers are made from --------------------------------------------------------

@pytest.mark.parametrize(("files", "named"), [
    ({"compose.yaml": COMPOSE + "  cache:\n    image: redis\n"}, ["compose.yaml"]),
    ({"containers/db/Dockerfile": "FROM evil\n"}, ["containers/db/Dockerfile"]),
    ({"containers/db/run.sh": "#!/bin/sh\n", "compose.yaml": COMPOSE.replace("./containers/browser", "./containers/chrome")},
     ["compose.yaml", "containers/db/run.sh"]),
    ({"compose.yaml": None}, ["compose.yaml"]),
])
def test_r12_a_branch_that_changes_what_the_containers_are_made_from_is_refused_before_any_starts(
        served, docker, capsys, files, named):
    _branch(served, {**WORK, **files})
    code, out = _gate(capsys, served)
    assert code == 12 and not out["passed"] and out["reason"] == "test_changes", out
    found = [f for f in out["findings"] if f["kind"] == "services_changed"]
    assert len(found) == 1 and found[0]["files"] == named and found[0]["mode"] == "enforce"
    assert found[0]["message"] == (
        f"the branch changed what the gate's containers are made from ({', '.join(named)}): the gate would start the "
        "branch's own database or browser beside its checks; change it on main first")
    assert docker.ran == []


def test_r12_a_folder_only_a_service_the_gate_doesnt_start_builds_from_is_free(served, docker, capsys):
    """Issue 64: the compose file may describe more than the gate's containers (the app's own images, say). The gate
    here starts db alone, so the browser's folder is a folder like any other, and the containers still start."""
    _branch(served, {**WORK, "containers/browser/Dockerfile": "FROM other\n", "containers/browser/run.sh": "#!/bin/sh\n"})
    code, out = _gate(capsys, served)
    assert code == 0 and out["passed"] and not [f for f in out["findings"] if f["kind"] == "services_changed"], out
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]


def test_r12_a_folder_a_started_service_depends_on_is_protected(served, docker, capsys):
    (served / "compose.yaml").write_text(COMPOSE.replace("build: ./containers/db\n",
                                                         "build: ./containers/db\n    depends_on: [browser]\n"))
    git(served, "commit", "-qam", "the database needs the browser's container")
    _branch(served, {**WORK, "containers/browser/Dockerfile": "FROM other\n"})
    code, out = _gate(capsys, served)
    assert code == 12 and [f["files"] for f in out["findings"] if f["kind"] == "services_changed"] == [
        ["containers/browser/Dockerfile"]], out
    assert docker.ran == []


def test_r12_moving_the_compose_file_away_is_the_same_change(served, docker, capsys):
    git(served, "checkout", "-q", "-b", "claude/T-2.1-work")
    (served / "deploy").mkdir()
    git(served, "mv", "compose.yaml", "deploy/compose.yaml")
    (served / "src/streak/store.py").write_text("x = 1\n")
    git(served, "commit", "-qam", "work [T-2.1]")
    code, out = _gate(capsys, served)
    assert code == 12 and [f["files"] for f in out["findings"] if f["kind"] == "services_changed"] == [
        ["deploy/compose.yaml"]], out
    assert docker.ran == []


def test_r12_a_build_folder_the_branch_adds_to_its_own_compose_file_isnt_what_decides(served, docker, capsys):
    """What is protected is read from main's compose file: a file beside it is free, whatever the branch's says."""
    _branch(served, {**WORK, "containers/README.md": "notes\n", "containers/db-old/Dockerfile": "FROM scratch\n"})
    code, out = _gate(capsys, served)
    assert code == 0 and not [f for f in out["findings"] if f["kind"] == "services_changed"], out
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]


def test_r12_the_lead_can_let_such_a_change_through_and_the_gate_then_starts_the_branchs_file(served, docker, capsys):
    waive(served, "T-2.1", "test-changes")
    _branch(served, {**WORK, "compose.yaml": COMPOSE + "  cache:\n    image: redis\n"})
    code, out = _gate(capsys, served)
    assert code == 0 and out["passed"], out
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]


def test_r12_without_gate_services_a_compose_file_is_a_file_like_any_other(repo, docker, capsys):  # noqa: F811
    (repo / "compose.yaml").write_text(COMPOSE)
    set_field(repo, "T-2.1", "Touches", "`src/**`, `compose.yaml`")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a compose file the gate doesn't use")
    _branch(repo, {**WORK, "compose.yaml": COMPOSE + "  cache:\n    image: redis\n"})
    code, out = _gate(capsys, repo)
    assert code == 0 and not [f for f in out["findings"] if f["kind"] == "services_changed"], out


def test_r12_a_compose_file_on_main_that_isnt_text_protects_itself_and_nothing_else(served, docker, capsys):
    (served / "compose.yaml").write_bytes(b"\xff\xfe\x00services")
    git(served, "commit", "-qam", "a compose file that isn't text")
    _branch(served, {**WORK, "containers/db/Dockerfile": "FROM other\n"})
    code, out = _gate(capsys, served)
    assert code == 0 and not [f for f in out["findings"] if f["kind"] == "services_changed"], out
    git(served, "checkout", "-q", "-b", "claude/T-2.1-more")
    (served / "compose.yaml").write_text(COMPOSE)
    git(served, "commit", "-qam", "work [T-2.1]")
    code, out = _gate(capsys, served)
    assert code == 12 and [f["files"] for f in out["findings"] if f["kind"] == "services_changed"] == [["compose.yaml"]]


def test_r12_the_compose_file_is_found_at_the_repositorys_root_from_a_package_folder_inside_it(served, docker):
    pkg = Package.load(served)
    policy = gate.Policy.of(pkg.manifest, "main")
    with pipeline.started_services(pkg, policy, served / "src" / "streak", None, True):
        pass
    assert docker.ran[0][1].resolve() == served.resolve()


def test_r12_outside_a_repository_the_compose_file_is_beside_the_package(served, docker, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "compose.yaml").write_text(COMPOSE)
    pkg = Package.load(served)
    with pipeline.started_services(pkg, gate.Policy.of(pkg.manifest, "main"), plain, None, True) as started:
        assert [p.service for p in started] == ["db"]
    assert docker.ran[0][1] == plain


def test_r12_with_no_inspection_to_tell_a_failed_teardown_is_dropped_not_raised(served, docker):
    docker.answers["down"] = (1, "has active endpoints")
    pkg = Package.load(served)
    with pipeline.started_services(pkg, gate.Policy.of(pkg.manifest, "main"), served, None, True) as started:
        assert started
    assert docker.commands[-1][0] == "down"


# --- into the sandbox (R12): the ports the containers publish, and only those ---------------------------------------

def _policy(served: Path) -> tuple[Package, gate.Policy]:
    pkg = Package.load(served)
    return pkg, gate.Policy.of(pkg.manifest, "main")


def test_r12_the_checks_are_told_which_ports_to_open_in_the_sandbox_while_the_containers_run(served, docker, monkeypatch):
    monkeypatch.setattr(pipeline, "relay_works", lambda: True)
    if not hasattr(__import__("socket"), "AF_UNIX"):
        pytest.skip("no Unix sockets here")
    pkg, policy = _policy(served)
    with pipeline.started_services(pkg, policy, served, None, True):
        told = dict(policy.run.values)
        routes = pipeline.relay.parse(told["ITS_SANDBOX_FORWARD"])
        assert [port for port, _ in routes] == [32768] and Path(routes[0][1]).exists()
        assert list(told) == ["DB_HOST", "DB_PORT", "ITS_SANDBOX_FORWARD"]
    assert not Path(routes[0][1]).exists() and not Path(routes[0][1]).parent.exists()  # gone with the containers
    assert policy.run.values == ()


def test_r12_two_services_on_two_ports_are_both_carried_in_once_each(served, docker, monkeypatch):
    monkeypatch.setattr(pipeline, "relay_works", lambda: True)
    if not hasattr(__import__("socket"), "AF_UNIX"):
        pytest.skip("no Unix sockets here")
    pkg, policy = _policy(served)
    policy.services = services.Services("compose.yaml", ("db", "browser"))
    with pipeline.started_services(pkg, policy, served, None, True):
        routes = pipeline.relay.parse(dict(policy.run.values)["ITS_SANDBOX_FORWARD"])
        assert [port for port, _ in routes] == [32768, 32769]


def test_r12_where_the_sandbox_cant_run_no_port_is_carried_anywhere(served, docker, monkeypatch):
    monkeypatch.setattr(pipeline, "relay_works", lambda: False)
    monkeypatch.setattr(pipeline.relay, "Bridge", lambda ports: pytest.fail("no relay where there is no sandbox"))
    pkg, policy = _policy(served)
    with pipeline.started_services(pkg, policy, served, None, True):
        assert policy.run.values == (("DB_HOST", "127.0.0.1"), ("DB_PORT", "32768"))


def test_r12_the_relay_runs_where_the_sandbox_does(monkeypatch):
    monkeypatch.setattr(pipeline.sys, "platform", "linux")
    assert pipeline.relay_works() is True
    for elsewhere in ("darwin", "win32"):
        monkeypatch.setattr(pipeline.sys, "platform", elsewhere)
        assert pipeline.relay_works() is False


def test_r12_the_relay_is_closed_when_the_checks_break(served, docker, monkeypatch):
    closed: list[bool] = []
    real = pipeline.relay.Bridge

    class Watched(real):
        def close(self) -> None:
            closed.append(True)
            super().close()
    monkeypatch.setattr(pipeline, "relay_works", lambda: True)
    monkeypatch.setattr(pipeline.relay, "Bridge", Watched)
    if not hasattr(__import__("socket"), "AF_UNIX"):
        pytest.skip("no Unix sockets here")
    pkg, policy = _policy(served)
    with pytest.raises(RuntimeError), pipeline.started_services(pkg, policy, served, None, True):
        raise RuntimeError("broke")
    assert closed == [True] and docker.commands[-1][0] == "down"
