"""`gate.time_limit` through a gate run (R18): each step gets what is left of the run's time, a run that reaches its
limit stops and fails with a check that says where the time went, and every run reports its steps' seconds.

The run's clock is the machine's plus what `skew.txt` holds, and a command of the test's can add to that file: a
"setup that took 1000 seconds" takes none. A command that must really be stopped sleeps for a minute."""
from __future__ import annotations

import functools
import json
import re
import subprocess
import time
from pathlib import Path

import pytest

from idea_to_scaffold import budget, pipeline, services
from idea_to_scaffold.cli import main

from ...test_landing import git_identity, py, repo, work_on  # noqa: F401 - fixtures
from ...test_parallel import git, run_json, set_field
from ...unit.services.test_services import Docker
from ..components.test_red_on_parent_components import APP, NEW_APP, PLACEHOLDER, RUN, set_command
from ..services.test_gate_services import COMPOSE, WORK, _branch, _gate

LIMIT = "(gate.time_limit in package.yaml)"
SLEEPS = "import time; time.sleep(60)"


class Run:
    """The repository's commands, which write down that they ran and can move the run's clock."""

    def __init__(self, root: Path, folder: Path) -> None:
        self.root, self.skew, self.log = root, folder / "skew.txt", folder / "ran.log"
        self.skew.write_text("0")
        self.log.write_text("")

    def clock(self) -> float:
        return time.monotonic() + float(self.skew.read_text())

    def jump(self, seconds: float) -> None:
        self.skew.write_text(str(float(self.skew.read_text()) + seconds))

    def command(self, name: str, *, jump: float = 0, again: float = 0, then: str = "") -> str:
        """A command that logs `name`, moves the clock by `jump` seconds (by `again` when it has run before), then
        runs the code `then`."""
        code = (f"import pathlib; g = pathlib.Path({str(self.log)!r}); ran = g.read_text(); "
                f"g.write_text(ran + {name!r} + chr(10)); f = pathlib.Path({str(self.skew)!r}); "
                f"f.write_text(str(float(f.read_text()) + ({again} if {name!r} in ran.split() else {jump})))")
        return py(code + (f"; {then}" if then else ""))

    def ran(self) -> list[str]:
        return self.log.read_text().split()

    def gate(self, **settings: object) -> None:
        """Set `gate` settings in package.yaml (None takes one out)."""
        manifest = self.root / "docs/planning/package.yaml"
        text = "".join(line for line in manifest.read_text().splitlines(keepends=True)
                       if not any(line.startswith(f"  {name}: ") for name in settings))
        assert "\ngate:\n" in text
        lines = "".join(f"  {name}: {json.dumps(value)}\n" for name, value in settings.items() if value is not None)
        manifest.write_text(text.replace("\ngate:\n", "\ngate:\n" + lines, 1))

    def commands(self, **commands: str) -> None:
        for name, command in commands.items():
            set_command(self.root, name, command)

    def commit(self, message: str = "settings") -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", message)


@pytest.fixture
def run(repo: Path, tmp_path: Path, monkeypatch) -> Run:  # noqa: F811
    """The Streak repository, as scaffolded with `time_limit: 900`, with commands that say they ran."""
    made = Run(repo, tmp_path)
    monkeypatch.setattr(pipeline, "Budget", functools.partial(budget.Budget, clock=made.clock))
    assert "\n  time_limit: 900\n" in (repo / "docs/planning/package.yaml").read_text()  # what its scaffold wrote
    made.commands(setup=made.command("setup"), test=made.command("test"), lint=made.command("lint"))
    made.commit("commands that say they ran")
    return made


def _out_of_time(out: dict) -> dict:
    assert not out["passed"] and out["reason"] == "check_failed" and out["message"] == "time_limit failed", out
    check = out["checks"][-1]
    assert check["name"] == "time_limit" and not check["passed"] and check["timed_out"] and check["exit_code"] == 124
    return check


# --- within the limit ------------------------------------------------------------------------------------------------

def test_r18_a_run_within_its_limit_passes_and_reports_each_steps_seconds(run, capsys):
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    assert code == 0 and out["passed"], out
    timing = out["timing"]
    assert timing["limit"] == 900.0 and [step["step"] for step in timing["steps"]] == [
        "setup", "test", "lint", "red on parent"]
    assert all(isinstance(step["seconds"], float) and 0 <= step["seconds"] < 60 for step in timing["steps"])
    assert sum(step["seconds"] for step in timing["steps"]) <= timing["seconds"] + 0.3 and timing["seconds"] < 120
    assert [(check["name"], check["seconds"]) for check in out["checks"]] == [
        (step["step"], step["seconds"]) for step in timing["steps"][1:3]]  # each check carries its own
    assert not any("time_limit" in check for check in out["checks"])


def test_r18_each_step_is_reported_with_the_time_it_took(run, capsys):
    run.commands(setup=run.command("setup", jump=61), test=run.command("test", jump=412.26),
                 lint=run.command("lint", jump=3))
    run.commit()
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    assert code == 0, out
    steps = {step["step"]: step["seconds"] for step in out["timing"]["steps"]}
    assert steps["setup"] == pytest.approx(61, abs=3) and steps["test"] == pytest.approx(412.3, abs=3)
    assert steps["lint"] == pytest.approx(3, abs=3) and out["timing"]["seconds"] == pytest.approx(476.3, abs=10)
    assert out["checks"][0]["seconds"] == steps["test"] and out["checks"][1]["seconds"] == steps["lint"]


def test_r18_without_the_setting_no_run_is_ever_out_of_time_and_its_steps_are_still_timed(run, capsys):
    run.gate(time_limit=None)
    run.commands(test=run.command("test", jump=10 ** 6))
    run.commit()
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    assert code == 0 and out["passed"], out
    assert out["timing"]["limit"] is None and out["timing"]["seconds"] > 10 ** 6
    assert [step["step"] for step in out["timing"]["steps"]] == ["setup", "test", "lint", "red on parent"]
    assert run.ran() == ["setup", "test", "lint"]


# --- out of time between steps ---------------------------------------------------------------------------------------

def test_r18_out_of_time_after_setup_no_check_runs_and_the_gate_fails_saying_where_the_time_went(run, capsys):
    run.commands(setup=run.command("setup", jump=1000))
    run.commit()
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    check = _out_of_time(out)
    assert code == 5 and [c["name"] for c in out["checks"]] == ["time_limit"]
    assert check["output"] == (f"[its] the gate's run reached its limit of 900 s {LIMIT}: test, lint didn't run. "
                               "Where the time went: setup 1000 s")
    assert run.ran() == ["setup"]  # and nothing ran after it
    assert out["timing"]["limit"] == 900.0 and out["timing"]["seconds"] >= 1000
    assert [step["step"] for step in out["timing"]["steps"]] == ["setup"]


def test_r18_out_of_time_after_a_check_the_checks_still_to_run_dont(run, capsys):
    run.commands(test=run.command("test", jump=1000))
    run.commit()
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    check = _out_of_time(out)
    assert code == 5 and [(c["name"], c["passed"]) for c in out["checks"]] == [("test", True), ("time_limit", False)]
    assert re.fullmatch(re.escape(f"[its] the gate's run reached its limit of 900 s {LIMIT}: lint didn't run. "
                                  "Where the time went: test 1000 s, setup ") + r"\d+ s", check["output"])
    assert run.ran() == ["setup", "test"]
    assert "time_limit" not in out["checks"][0]  # the check that passed isn't the one that was stopped


def test_r18_exactly_at_the_limit_is_out_of_time(run, capsys, monkeypatch):
    class Stopped:
        now = 100.0
    monkeypatch.setattr(pipeline, "Budget", functools.partial(budget.Budget, clock=lambda: Stopped.now))
    run.gate(time_limit=50)
    run.commit()
    _branch(run.root, WORK)
    real = pipeline.judge.CheckRunner.setup

    def setup(self, *args, **kwargs):  # the clock moves only here: setup takes 50 seconds to the tick
        Stopped.now += 50
        return real(self, *args, **kwargs)
    monkeypatch.setattr(pipeline.judge.CheckRunner, "setup", setup)
    code, out = _gate(capsys, run.root)
    assert _out_of_time(out)["output"] == (f"[its] the gate's run reached its limit of 50 s {LIMIT}: test, lint didn't "
                                           "run. Where the time went: setup 50 s")
    assert out["timing"] == {"limit": 50.0, "seconds": 50.0, "steps": [{"step": "setup", "seconds": 50.0}]}


def test_r18_out_of_time_after_the_last_check_red_on_parent_doesnt_run(run, capsys):
    run.commands(lint=run.command("lint", jump=1000))
    run.commit()
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    check = _out_of_time(out)
    assert code == 5 and [(c["name"], c["passed"]) for c in out["checks"]] == [
        ("test", True), ("lint", True), ("time_limit", False)]
    assert check["output"].startswith(f"[its] the gate's run reached its limit of 900 s {LIMIT}: red on parent didn't "
                                      "run. Where the time went: lint 1000 s, ")
    assert out["red_on_parent"] is None


def test_r18_its_done_shows_the_agent_the_same_failed_check(run, capsys):
    run.commands(test=run.command("test", jump=1000))
    run.commit()
    _branch(run.root, WORK)
    code, out = run_json(capsys, "done", "T-2.1", str(run.root))
    assert code == 5 and out["error"]["code"] == "check_failed", out
    assert out["error"]["message"].startswith("T-2.1 is not done: time_limit failed")
    checks = out["error"]["checks"]
    assert [(c["name"], c["passed"]) for c in checks] == [("test", True), ("time_limit", False)]
    assert checks[-1]["output"] == (f"[its] the gate's run reached its limit of 900 s {LIMIT}: lint didn't run. "
                                    "Where the time went: test 1000 s")
    assert run.ran() == ["test"]  # done ran in place: no setup, and no lint once the time was gone


# --- a step the limit stops ------------------------------------------------------------------------------------------

def _stopped(check: dict, name: str, where: str) -> None:
    assert not check["passed"] and check["timed_out"] and check["time_limit"] is True and check["exit_code"] == 124
    last = check["output"].splitlines()[-1]
    assert re.fullmatch(re.escape(f"[its] {name} was stopped: the gate's run reached its limit of 900 s {LIMIT}. "
                                  "Where the time went: ") + where, last), last
    assert "gate.timeout" not in check["output"]  # it was the run's limit, not the check's own


def test_r18_a_check_gets_what_is_left_of_the_runs_time_and_is_stopped_when_it_is_gone(run, capsys):
    # Setup leaves 10 real seconds. With 3, a slow runner (Windows in CI) spent them before the test's process
    # began, and the run ended as out of time with no check stopped.
    run.commands(setup=run.command("setup", jump=890), test=run.command("test", then=SLEEPS))
    run.commit()
    _branch(run.root, WORK)
    began = time.monotonic()
    code, out = _gate(capsys, run.root)
    assert time.monotonic() - began < 45  # stopped after the 10 seconds that were left, not its own 600 or its 60
    assert code == 5 and out["reason"] == "check_failed" and out["message"] == "test failed", out
    assert [c["name"] for c in out["checks"]] == ["test"]
    _stopped(out["checks"][0], "test", r"setup 89\d s, test ([1-9]|10) s")
    assert run.ran() == ["setup", "test"] and out["timing"]["seconds"] >= 900


def test_r18_a_check_stopped_by_its_own_shorter_limit_says_that(run, capsys):
    run.gate(timeout=2)
    run.commands(test=run.command("test", then=SLEEPS))
    run.commit()
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    check = out["checks"][0]
    assert code == 5 and check["timed_out"] and "time_limit" not in check, out
    assert check["output"].splitlines()[-1] == ("[its] test ran for more than 2 s; its process tree was killed "
                                                "(gate.timeout in package.yaml sets the limit)")
    assert out["timing"]["seconds"] < 60 and [c["name"] for c in out["checks"]] == ["test"]


def test_r18_its_done_goes_on_to_say_what_didnt_run_after_a_check_was_stopped(run, capsys):
    run.commands(test=run.command("test", then=SLEEPS))
    run.commit()
    set_field(run.root, "T-2.1", "Verify", f"`{run.command('verify', jump=890)}`")
    _branch(run.root, WORK)
    code, out = run_json(capsys, "done", "T-2.1", str(run.root))
    checks = out["error"]["checks"]
    assert code == 5 and [(c["name"], c["passed"]) for c in checks] == [
        ("verify", True), ("test", False), ("time_limit", False)], out
    _stopped(checks[1], "test", r"verify 89\d s, test ([1-9]|10) s")
    assert re.match(r"lint didn't run\. Where the time went: verify 89\d s, ", checks[2]["output"].split(": ", 1)[1])
    assert out["error"]["message"].startswith("T-2.1 is not done: test, time_limit failed")
    assert run.ran() == ["verify", "test"]


# --- components ------------------------------------------------------------------------------------------------------

@pytest.fixture
def mono(run: Run) -> Run:
    """`run` with two components, `web` and `api`, each with a setup and a test that say they ran."""
    manifest = run.root / "docs/planning/package.yaml"
    text = manifest.read_text() + "\ncomponents:\n"
    for name in ("web", "api"):
        text += (f"  {name}:\n    path: apps/{name}\n    language: python\n    commands:\n"
                 f"      setup: {json.dumps(run.command(f'{name}:setup'))}\n      test: {json.dumps(RUN)}\n")
        (run.root / f"apps/{name}/tests").mkdir(parents=True)
        (run.root / f"apps/{name}/app.py").write_text(APP)
        (run.root / f"apps/{name}/tests/test_app.py").write_text(PLACEHOLDER)
    manifest.write_text(text)
    set_field(run.root, "T-2.1", "Touches", "`apps/**`")
    set_field(run.root, "T-2.1", "Components", "web, api")
    run.commit("components")
    return run


def _component_setup(run: Run, name: str, command: str) -> None:
    manifest = run.root / "docs/planning/package.yaml"
    old = json.dumps(run.command(f"{name}:setup"))
    assert manifest.read_text().count(old) == 1
    manifest.write_text(manifest.read_text().replace(old, json.dumps(command)))


BOTH = {"apps/web/app.py": NEW_APP, "apps/api/app.py": NEW_APP}


def test_r18_out_of_time_after_setup_no_components_setup_runs(mono, capsys):
    mono.commands(setup=mono.command("setup", jump=1000))
    mono.commit()
    _branch(mono.root, BOTH)
    code, out = _gate(capsys, mono.root)
    check = _out_of_time(out)
    assert code == 5 and [c["name"] for c in out["checks"]] == ["time_limit"]
    assert check["output"] == (f"[its] the gate's run reached its limit of 900 s {LIMIT}: web:setup, api:setup, test, "
                               "lint, web:test, api:test didn't run. Where the time went: setup 1000 s")
    assert mono.ran() == ["setup"]


def test_r18_out_of_time_after_one_components_setup_the_next_doesnt_run(mono, capsys):
    _component_setup(mono, "web", mono.command("web:setup", jump=1000))
    mono.commit()
    _branch(mono.root, BOTH)
    code, out = _gate(capsys, mono.root)
    check = _out_of_time(out)
    assert re.fullmatch(re.escape(f"[its] the gate's run reached its limit of 900 s {LIMIT}: api:setup, test, lint, "
                                  "web:test, api:test didn't run. Where the time went: web:setup 1000 s, setup ")
                        + r"\d+ s", check["output"])
    assert mono.ran() == ["setup", "web:setup"]


def test_r18_out_of_time_after_the_last_setup_no_check_runs(mono, capsys):
    _component_setup(mono, "api", mono.command("api:setup", jump=1000))
    mono.commit()
    _branch(mono.root, BOTH)
    code, out = _gate(capsys, mono.root)
    assert _out_of_time(out)["output"].split(": ", 1)[1].startswith("test, lint, web:test, api:test didn't run.")
    assert mono.ran() == ["setup", "web:setup", "api:setup"]


def test_r18_a_components_setup_gets_what_is_left_and_is_stopped_when_it_is_gone(mono, capsys):
    mono.commands(setup=mono.command("setup", jump=890))
    _component_setup(mono, "web", mono.command("web:setup", then=SLEEPS))
    mono.commit()
    _branch(mono.root, BOTH)
    began = time.monotonic()
    code, out = _gate(capsys, mono.root)
    assert time.monotonic() - began < 45
    assert code == 5 and out["reason"] == "check_failed" and out["message"].startswith("web:setup ("), out
    assert [c["name"] for c in out["checks"]] == ["web:setup"]
    _stopped(out["checks"][0], "web:setup", r"setup 89\d s, web:setup ([1-9]|10) s")
    assert mono.ran() == ["setup", "web:setup"]
    assert [step["step"] for step in out["timing"]["steps"]] == ["setup", "web:setup"]


# --- red on parent ---------------------------------------------------------------------------------------------------

RED_SLOW = ("import time\n\nfrom app import value\n\n\ndef test_value():\n    if value() != 2:\n        time.sleep(60)\n"
            "    assert value() == 2\n")  # fails on the parent's app.py, after a minute
RED_FAST = "from app import value\n\n\ndef test_value():\n    assert value() == 2\n"


def test_r18_red_on_parent_is_timed_as_a_step(mono, capsys):
    _branch(mono.root, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED_FAST})
    code, out = _gate(capsys, mono.root)
    assert code == 0 and out["red_on_parent"]["red"] is True, out
    assert [step["step"] for step in out["timing"]["steps"]] == ["setup", "api:setup", "test", "lint", "api:test",
                                                                 "red on parent"]
    assert mono.ran() == ["setup", "api:setup", "test", "lint", "setup", "api:setup"]  # the parent is set up too


def test_r18_out_of_time_on_the_parent_the_gate_fails_rather_than_call_the_tests_red(mono, capsys):
    _component_setup(mono, "api", mono.command("api:setup", again=1000))  # the second time: on the parent
    mono.commit()
    _branch(mono.root, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED_FAST})
    code, out = _gate(capsys, mono.root)
    check = _out_of_time(out)
    assert code == 5 and [(c["name"], c["passed"]) for c in out["checks"]] == [
        ("test", True), ("lint", True), ("api:test", True), ("time_limit", False)]
    assert check["output"].startswith(f"[its] the gate's run reached its limit of 900 s {LIMIT}: red on parent was "
                                      "stopped. Where the time went: red on parent 100")
    assert out["red_on_parent"] is None and not out["findings"]


def test_r18_the_parents_run_gets_what_is_left_of_the_time_too(mono, capsys):
    _component_setup(mono, "api", mono.command("api:setup", again=890))
    mono.commit()
    _branch(mono.root, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED_SLOW})
    began = time.monotonic()
    code, out = _gate(capsys, mono.root)
    assert time.monotonic() - began < 45  # the test that sleeps for a minute on the parent was stopped
    assert _out_of_time(out)["output"].split(": ", 1)[1].startswith("red on parent was stopped. Where")


def test_r18_each_command_on_the_parent_gets_what_is_left_when_it_starts(mono, capsys, monkeypatch):
    from idea_to_scaffold import gating
    seen: list[tuple[str, float]] = []
    real = gating.run_check

    def watched(check, where, settings, **kwargs):
        seen.append((check.name, settings.timeout))
        return real(check, where, settings, **kwargs)
    monkeypatch.setattr(gating, "run_check", watched)
    mono.gate(timeout=600)
    mono.commands(setup=mono.command("setup", jump=500, again=100))
    _component_setup(mono, "api", mono.command("api:setup", again=250))
    mono.commit()
    _branch(mono.root, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED_FAST})
    code, out = _gate(capsys, mono.root)
    assert code == 0 and out["red_on_parent"]["red"] is True, out
    assert [name for name, _ in seen] == ["setup", "api:setup", "verify"]
    assert 380 < seen[0][1] <= 400   # 900, less the 500 the first setup took
    assert 280 < seen[1][1] <= 300   # less the 100 the parent's setup took
    assert 30 < seen[2][1] <= 50     # less the 250 the component's setup took there
    assert Policy_run_timeout(mono) == 600  # and the package's own setting is what it was


def Policy_run_timeout(run: Run) -> float:
    from idea_to_scaffold.gate import Policy
    from idea_to_scaffold.package import Package
    return Policy.of(Package.load(run.root / "docs/planning").manifest, "test").run.timeout


def test_r18_red_on_parent_run_by_itself_uses_the_packages_own_settings(mono, capsys, monkeypatch):
    from idea_to_scaffold import gating
    seen: list[float] = []
    real = gating.run_check
    monkeypatch.setattr(gating, "run_check", lambda check, where, settings, **kwargs: (
        seen.append(settings.timeout), real(check, where, settings, **kwargs))[1])
    monkeypatch.setattr(pipeline, "red_on_parent", lambda *args, settings, **kwargs: gating.red_on_parent(
        *args, **kwargs))  # as a caller that passes no settings calls it
    mono.gate(timeout=77)
    mono.commit()
    _branch(mono.root, {"apps/api/app.py": NEW_APP, "apps/api/tests/test_app.py": RED_FAST})
    code, out = _gate(capsys, mono.root)
    assert code == 0 and out["red_on_parent"]["red"] is True, out
    assert seen == [77, 77, 77]


# --- the containers --------------------------------------------------------------------------------------------------

@pytest.fixture
def docker(run: Run, monkeypatch) -> Docker:
    """`run` with `gate.services`, and Docker's part played: `docker.takes` seconds pass while `up` runs."""
    played = Docker()
    played.takes = 0.0

    def timed(argv, *args, **kwargs):
        if "up" in argv:
            run.jump(played.takes)
        return played(argv, *args, **kwargs)
    monkeypatch.setattr(pipeline.services, "Compose", functools.partial(services.Compose, run=timed))
    run.gate(services={"start": ["db"]})
    (run.root / "compose.yaml").write_text(COMPOSE)
    set_field(run.root, "T-2.1", "Touches", "`src/**`")
    run.commit("containers for the gate")
    return played


def test_r18_the_containers_are_timed_as_the_first_step(run, docker, capsys):
    docker.takes = 95
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    assert code == 0, out
    steps = out["timing"]["steps"]
    assert [step["step"] for step in steps] == ["services", "setup", "test", "lint", "red on parent"]
    assert steps[0]["seconds"] == pytest.approx(95, abs=3)
    assert docker.commands[0] == ["up", "-d", "--wait", "--wait-timeout", "300", "db"]  # their own limit: less than 900


def test_r18_the_containers_wait_no_longer_than_the_runs_limit(run, docker, capsys):
    run.gate(time_limit=120)
    run.commit()
    _branch(run.root, WORK)
    assert _gate(capsys, run.root)[0] == 0
    wait = docker.commands[0][4]
    assert docker.commands[0][:4] == ["up", "-d", "--wait", "--wait-timeout"] and 110 <= int(wait) <= 120


def test_r18_containers_that_took_all_the_time_leave_none_for_setup(run, docker, capsys):
    docker.takes = 1000
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    check = _out_of_time(out)
    assert check["output"] == (f"[its] the gate's run reached its limit of 900 s {LIMIT}: setup, test, lint didn't "
                               "run. Where the time went: services 1000 s")
    assert run.ran() == [] and docker.commands[-1][0] == "down"  # and they were removed all the same


def test_r18_setup_gets_what_the_containers_left_and_is_stopped_when_it_is_gone(run, docker, capsys):
    docker.takes = 890
    run.commands(setup=run.command("setup", then=SLEEPS))
    run.commit()
    _branch(run.root, WORK)
    began = time.monotonic()
    code, out = _gate(capsys, run.root)
    assert time.monotonic() - began < 45
    assert code == 5 and out["message"].startswith("setup (") and [c["name"] for c in out["checks"]] == ["setup"], out
    _stopped(out["checks"][0], "setup", r"services 89\d s, setup ([1-9]|10) s")


def test_r18_containers_still_not_healthy_when_the_time_is_gone_say_it_was_the_runs_limit(run, docker, capsys):
    docker.takes = 900
    docker.answers["up"] = subprocess.TimeoutExpired("docker", 905)
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    assert code == 5 and out["message"] == "services failed" and [c["name"] for c in out["checks"]] == ["services"]
    check = out["checks"][0]
    assert check["kind"] == "timeout" and check["time_limit"] is True and check["timed_out"]
    assert check["output"] == (f"[its] services was stopped: the gate's run reached its limit of 900 s {LIMIT}. "
                               "Where the time went: services 900 s")
    assert out["timing"]["steps"] == [{"step": "services", "seconds": 900.0}] and out["timing"]["limit"] == 900.0


def test_r18_containers_that_ran_out_of_their_own_wait_say_that(run, docker, capsys):
    docker.takes = 300
    docker.answers["up"] = subprocess.TimeoutExpired("docker", 305)
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    check = out["checks"][0]
    assert code == 5 and check["kind"] == "timeout" and "time_limit" not in check and "timed_out" not in check
    assert check["output"] == ("[its] the gate's containers didn't start: they weren't healthy within 300 seconds; "
                               "the checks that need them were not run")
    assert out["timing"]["steps"][0]["step"] == "services"


def test_r18_containers_that_failed_another_way_as_the_time_ran_out_say_why_they_failed(run, docker, capsys):
    docker.takes = 1000
    docker.answers["up"] = FileNotFoundError("docker")
    _branch(run.root, WORK)
    code, out = _gate(capsys, run.root)
    check = out["checks"][0]
    assert check["kind"] == "docker_missing" and "time_limit" not in check and "timed_out" not in check
    assert check["output"].startswith("[its] the gate's containers didn't start: Docker isn't installed")


# --- its land --------------------------------------------------------------------------------------------------------

def _finish(run: Run, capsys) -> None:
    """An agent's whole turn on T-2.1 in a worktree of its own, ready for the lead to land."""
    _, started = run_json(capsys, "start", "T-2.1", str(run.root), "--worktree")
    work_on(Path(started["claim"]["worktree"]), "T-2.1", "src/streak/store.py", "x = 1\n")
    run.skew.write_text("0")  # its start set the worktree up: the land's run starts from nothing
    run.log.write_text("")


def test_r18_a_landed_item_carries_where_its_checks_time_went(run, capsys):
    run.commands(setup=run.command("setup", jump=61))
    run.commit()
    _finish(run, capsys)
    code, out = run_json(capsys, "land", "--dir", str(run.root))
    assert code == 0 and out["landed"], out
    timing = out["landed"][0]["timing"]
    assert timing["limit"] == 900.0 and timing["seconds"] == pytest.approx(61, abs=10)
    assert [step["step"] for step in timing["steps"]][:3] == ["setup", "test", "lint"]


def test_r18_land_doesnt_land_a_merge_whose_checks_ran_out_of_time(run, capsys):
    run.commands(test=run.command("test", jump=1000))
    run.commit()
    _finish(run, capsys)
    code, out = run_json(capsys, "land", "--dir", str(run.root))
    assert code == 7 and not out["landed"], out
    skipped = out["skipped"][0]
    assert skipped["reason"] == "check_failed" and skipped["message"] == (
        "time_limit failed on the merged result; T-2.1 was not landed")
    assert [(c["name"], c["passed"]) for c in skipped["checks"]] == [("test", True), ("time_limit", False)]
    assert skipped["checks"][-1]["output"].split(": ", 1)[1].startswith("lint didn't run. Where the time went: test")
    assert run.ran() == ["setup", "test"]  # and nothing was run again on main to see whose fault it is
    assert not (run.root / "src/streak/store.py").exists() or (run.root / "src/streak/store.py").read_text() != "x = 1\n"


def test_r18_land_doesnt_run_a_check_the_limit_stopped_again_on_main(run, capsys):
    run.commands(setup=run.command("setup", jump=890), test=run.command("test", then=SLEEPS))
    run.commit()
    _finish(run, capsys)
    began = time.monotonic()
    code, out = run_json(capsys, "land", "--dir", str(run.root))
    skipped = out["skipped"][0]
    assert time.monotonic() - began < 45
    assert code == 7 and skipped["reason"] == "check_failed" and "base_check" not in skipped, out
    assert skipped["message"] == "test failed on the merged result; T-2.1 was not landed"
    _stopped(skipped["checks"][-1], "test", r"setup 89\d s, test ([1-9]|10) s")
    assert run.ran() == ["setup", "test"]  # once each: main wasn't set up and tested to see whether it fails there too


def test_r18_land_still_asks_main_about_a_check_that_failed_within_the_time(run, capsys):
    run.commands(test=run.command("test", then="raise SystemExit(3)"))
    run.commit()
    _finish(run, capsys)
    code, out = run_json(capsys, "land", "--dir", str(run.root))
    assert code == 7 and out["skipped"][0]["reason"] == "base_failing", out
    assert run.ran() == ["setup", "test", "setup", "test"]  # the merge, then main


def test_r18_the_test_strength_check_gets_what_is_left_of_the_time(run, capsys, monkeypatch):
    asked: dict = {}

    def check(pkg, inspection, here, verify, settings, *, timeout, **kwargs):
        asked.update(timeout=timeout, each=settings.timeout, verify=verify.name)
        return None
    monkeypatch.setattr(pipeline.mutation, "check", check)
    monkeypatch.setattr(pipeline.mutation, "finding", lambda tested: None)
    run.gate(mutation="warn", mutation_timeout=120, timeout=600)
    run.commands(setup=run.command("setup", jump=850))
    run.commit()
    _finish(run, capsys)
    code, out = run_json(capsys, "land", "--dir", str(run.root))
    assert code == 0 and out["landed"], out
    assert asked["verify"] == "test" and 30 < asked["timeout"] <= 50 and 30 < asked["each"] <= 50  # not 120 and 600
    assert [step["step"] for step in out["landed"][0]["timing"]["steps"]][-2:] == ["red on parent", "strength"]


def test_r18_with_time_to_spare_the_test_strength_check_keeps_its_own_limits(run, capsys, monkeypatch):
    asked: dict = {}
    monkeypatch.setattr(pipeline.mutation, "check", lambda pkg, inspection, here, verify, settings, *, timeout,
                        **kwargs: asked.update(timeout=timeout, each=settings.timeout))
    monkeypatch.setattr(pipeline.mutation, "finding", lambda tested: None)
    run.gate(mutation="warn", mutation_timeout=120, timeout=600)
    run.commit()
    _finish(run, capsys)
    code, out = run_json(capsys, "land", "--dir", str(run.root))
    assert code == 0 and asked == {"timeout": 120, "each": 600}, (out, asked)


# --- its validate ----------------------------------------------------------------------------------------------------

def _validate(capsys, run: Run, value: object) -> tuple[int, dict]:
    run.gate(time_limit=None)
    manifest = run.root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace("\ngate:\n", f"\ngate:\n  time_limit: {value}\n", 1))
    capsys.readouterr()
    code = main(["validate", str(run.root), "--json"])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("value", [900, 0.5, 86400])
def test_r18_validate_accepts_a_limit_in_seconds(run, capsys, value):
    code, report = _validate(capsys, run, value)
    assert code == 0 and not [e for e in report["errors"] + report["warnings"] if "time_limit" in e], report


def test_r18_validate_says_nothing_when_no_limit_is_set(run, capsys):
    run.gate(time_limit=None)
    capsys.readouterr()
    code = main(["validate", str(run.root), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert code == 0 and not [e for e in report["errors"] + report["warnings"] if "time_limit" in e], report


@pytest.mark.parametrize("value, says", [
    (0, "package.yaml: gate.time_limit must be a number of seconds above 0, not 0"),
    (-900, "package.yaml: gate.time_limit must be a number of seconds above 0, not -900"),
    ("15m", "package.yaml: gate.time_limit must be a number of seconds, not str"),
    ("true", "package.yaml: gate.time_limit must be a number of seconds, not bool"),
    (".inf", "package.yaml: gate.time_limit must be a number of seconds above 0, not inf"),
    ("[900]", "package.yaml: gate.time_limit must be a number of seconds, not list"),
])
def test_r18_validate_fails_on_a_limit_that_cant_be_one(run, capsys, value, says):
    code, report = _validate(capsys, run, value)
    assert code != 0 and [e for e in report["errors"] if "time_limit" in e] == [says], report


# --- for a person ----------------------------------------------------------------------------------------------------

def test_r18_the_text_output_has_a_line_on_where_the_time_went(run, capsys):
    run.commands(setup=run.command("setup", jump=61), test=run.command("test", jump=412))
    run.commit()
    _branch(run.root, WORK)
    capsys.readouterr()
    assert main(["gate", "HEAD", str(run.root)]) == 0
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("  time: "))
    assert re.fullmatch(r"  time: 47\d(\.\d)? s of the 900 s it may take \(gate\.time_limit\): test 41\d(\.\d)? s, "
                        r"setup 6\d(\.\d)? s, .*", line), line


def test_r18_the_text_output_of_a_run_out_of_time_says_what_didnt_run(run, capsys):
    run.commands(setup=run.command("setup", jump=1000))
    run.commit()
    _branch(run.root, WORK)
    capsys.readouterr()
    assert main(["gate", "HEAD", str(run.root)]) == 5
    printed = capsys.readouterr().out
    assert "  time_limit failed\n" in printed and "  failed: time_limit: \n" in printed
    assert (f"[its] the gate's run reached its limit of 900 s {LIMIT}: test, lint didn't run. Where the time went: "
            "setup 1000 s\n") in printed
    # the real seconds the run took are in these numbers too: a slow runner (Windows in CI) adds twenty or more
    assert re.search(r"\n  time: 10\d\d(\.\d)? s of the 900 s it may take \(gate\.time_limit\): setup 10\d\d", printed)


def test_r18_without_a_limit_the_line_has_the_time_alone(run, capsys):
    run.gate(time_limit=None)
    run.commit()
    _branch(run.root, WORK)
    capsys.readouterr()
    assert main(["gate", "HEAD", str(run.root)]) == 0
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("  time: "))
    assert re.fullmatch(r"  time: \d+(\.\d)? s: .*\d s", line) and "gate.time_limit" not in line, line
