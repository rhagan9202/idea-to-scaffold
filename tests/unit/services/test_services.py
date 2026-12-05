"""The containers a gate run starts (idea_to_scaffold.services): what package.yaml asks for, the Docker commands,
and what Docker's answers mean (R12, R14). Docker's output here is recorded from Docker Compose 5.7."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.services import (
    Compose,
    Port,
    ServiceError,
    Services,
    compose_command,
    explain,
    parse_services,
    port_variables,
    project_name,
    read_ports,
)

DB = {"Service": "db", "State": "running", "Health": "healthy", "Name": "its-fx-db-1",
      "Publishers": [{"URL": "127.0.0.1", "TargetPort": 5432, "PublishedPort": 32768, "Protocol": "tcp"}]}
BROWSER = {"Service": "browser", "State": "running", "Health": "healthy", "Name": "its-fx-browser-1",
           "Publishers": [{"URL": "127.0.0.1", "TargetPort": 3000, "PublishedPort": 32769, "Protocol": "tcp"}]}
PS = json.dumps(BROWSER) + "\n" + json.dumps(DB) + "\n"
DB_PORT = Port("db", 5432, "127.0.0.1", 32768)
BROWSER_PORT = Port("browser", 3000, "127.0.0.1", 32769)

# what Docker printed, and the exit code it printed it with
NOT_RUNNING = ("failed to connect to the docker API at unix:///var/run/docker.sock; check if the path is correct and "
               "if the daemon is running: dial unix /var/run/docker.sock: connect: no such file or directory")
NOT_RUNNING_OLD = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"
NO_COMPOSE = "docker: unknown command: docker compose\n\nRun 'docker --help' for more information"
NO_COMPOSE_OLD = "docker: 'compose' is not a docker command.\nSee 'docker --help'"
NO_FILE = 'compose file "/repo/compose.yaml" is invalid: open /repo/compose.yaml: no such file or directory'
NO_SERVICE = "no such service: cache"
UNHEALTHY = " Container its-x-db-1 Waiting \ncontainer its-x-db-1 is unhealthy"
EXITED = " Container its-x-browser-1 Waiting \ncontainer its-x-browser-1 exited (1)"


# --- what package.yaml asks for -------------------------------------------------------------------------------------

def test_r12_no_services_setting_is_no_services_and_no_problem():
    assert parse_services(None) == (None, [])


def test_r12_services_name_the_compose_file_and_what_to_start():
    assert parse_services({"compose": "compose.yaml", "start": ["db"]}) == (Services("compose.yaml", ("db",)), [])
    assert parse_services({"compose": " ./deploy/compose.yaml ", "start": ["db", "cache_1", "a-b"]}) == (
        Services("deploy/compose.yaml", ("db", "cache_1", "a-b")), [])


def test_r12_the_compose_file_is_compose_yaml_unless_named():
    assert parse_services({"start": ["db"]}) == (Services("compose.yaml", ("db",)), [])


@pytest.mark.parametrize("written, problem", [
    ("db", "gate.services must be a mapping (compose, start, acceptance, migrate), not str"),
    (["db"], "gate.services must be a mapping (compose, start, acceptance, migrate), not list"),
    ({"start": ["db"], "stop": []}, "gate.services.stop isn't a setting (compose, start, acceptance, migrate)"),
    ({}, "gate.services.start is required: the compose services a gate run starts"),
    ({"start": []}, "gate.services.start is required: the compose services a gate run starts"),
    ({"start": "db"}, "gate.services.start must be a list of service names, not str"),
    ({"start": ["db", 5]}, "gate.services.start: 5 isn't a service name (letters, digits, - and _)"),
    ({"start": ["DB"]}, "gate.services.start: 'DB' isn't a service name (letters, digits, - and _)"),
    ({"start": ["db", "--volumes"]}, "gate.services.start: '--volumes' isn't a service name (letters, digits, - and _)"),
    ({"start": ["db", "db"]}, "gate.services.start names db twice"),
    ({"start": ["db"], "compose": 5}, "gate.services.compose must be text, not int"),
    ({"start": ["db"], "compose": "/etc/compose.yaml"},
     "gate.services.compose '/etc/compose.yaml' must be relative to the repository root"),
    ({"start": ["db"], "compose": "../compose.yaml"}, "gate.services.compose '../compose.yaml' can't leave the repository (..)"),
    ({"start": ["db"], "compose": "a\\compose.yaml"}, "gate.services.compose 'a\\\\compose.yaml' must use / between folders"),
    ({"start": ["db"], "compose": " "}, "gate.services.compose is required"),
])
def test_r12_a_services_setting_that_isnt_well_formed_is_a_problem_and_starts_nothing(written, problem):
    assert parse_services(written) == (None, [problem])


def test_r12_every_problem_is_reported_at_once():
    found, problems = parse_services({"start": ["DB"], "compose": 5, "x": 1})
    assert found is None and len(problems) == 3


@given(st.recursive(st.none() | st.booleans() | st.integers() | st.text(max_size=8),
                    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner, max_size=3),
                    max_leaves=8))
def test_r12_property_parsing_never_raises_and_gives_services_or_problems(written):
    found, problems = parse_services(written)
    assert (found is None) == bool(problems) or written is None
    if found is not None:
        assert found.start and not found.compose.startswith(("/", "..")) and len(set(found.start)) == len(found.start)


# --- the commands -----------------------------------------------------------------------------------------------------

def test_r12_a_compose_command_names_the_file_and_the_project():
    assert compose_command("compose.yaml", "its-streak-ab12", "up", "-d") == [
        "docker", "compose", "-f", "compose.yaml", "-p", "its-streak-ab12", "up", "-d"]


@pytest.mark.parametrize("slug, name", [
    ("streak", "its-streak-ab12"), ("Gov App_Builder!", "its-gov-app-builder-ab12"), ("", "its-ab12"),
    ("--x--", "its-x-ab12"), ("a" * 80, "its-" + "a" * 40 + "-ab12"),
])
def test_r12_a_project_name_is_one_docker_takes_and_ends_with_the_runs_token(slug, name):
    assert project_name(slug, "ab12") == name


@given(st.text(max_size=60))
def test_r12_property_a_project_name_is_always_valid_for_compose(slug):
    import re
    assert re.fullmatch(r"its-(?:[a-z0-9]+(?:[-_][a-z0-9]+)*-)?ab12", project_name(slug, "ab12"))


def test_r12_each_started_service_is_asked_for_any_free_port():
    assert port_variables(("db", "my-cache")) == {"DB_PORT": "0", "MY_CACHE_PORT": "0"}
    assert port_variables(()) == {}


# --- reading the ports ------------------------------------------------------------------------------------------------

def test_r12_the_ports_are_read_from_compose_ps_one_record_a_line():
    assert read_ports(PS) == [BROWSER_PORT, DB_PORT]


def test_r12_the_ports_are_read_from_the_older_one_array_form():
    assert read_ports(json.dumps([DB, BROWSER])) == [DB_PORT, BROWSER_PORT]


def test_r12_a_service_with_no_published_port_has_none_and_one_with_two_has_both():
    quiet = {"Service": "worker", "Publishers": None}
    two = {"Service": "web", "Publishers": [{"URL": "0.0.0.0", "TargetPort": 80, "PublishedPort": 8080},
                                           {"URL": "::", "TargetPort": 80, "PublishedPort": 8080},
                                           {"URL": "", "TargetPort": 443, "PublishedPort": 0}]}
    assert read_ports(json.dumps(quiet) + "\n" + json.dumps(two)) == [Port("web", 80, "0.0.0.0", 8080), Port("web", 80, "::", 8080)]


@pytest.mark.parametrize("output", ["", "\n\n", "not json", "{", "[1, 2]", '"text"', "{}", '{"Service": 5}',
                                    '{"Service": "db", "Publishers": "none"}',
                                    '{"Service": "db", "Publishers": [5, {"TargetPort": "x", "PublishedPort": 1}]}',
                                    '{"Service": "db", "Publishers": [{"TargetPort": true, "PublishedPort": 1}]}'])
def test_r12_output_that_isnt_what_compose_prints_has_no_ports(output):
    assert read_ports(output) == []


@given(st.text(max_size=200))
def test_r12_property_reading_ports_never_raises(output):
    assert all(isinstance(port, Port) and port.published > 0 for port in read_ports(output))


@given(st.lists(st.tuples(st.sampled_from(["db", "web", "browser"]), st.integers(1, 65535), st.integers(1, 65535)),
                max_size=5))
def test_r12_property_every_published_port_is_read_back(entries):
    lines = "\n".join(json.dumps({"Service": s, "Publishers": [{"URL": "127.0.0.1", "TargetPort": t, "PublishedPort": p}]})
                      for s, t, p in entries)
    assert read_ports(lines) == [Port(s, t, "127.0.0.1", p) for s, t, p in entries]


# --- what Docker's answer means -------------------------------------------------------------------------------------

@pytest.mark.parametrize("output, kind, says", [
    (NOT_RUNNING, "docker_not_running", "Docker isn't running"),
    (NOT_RUNNING_OLD, "docker_not_running", "Docker isn't running"),
    (NO_COMPOSE, "compose_missing", "Docker Compose isn't installed"),
    (NO_COMPOSE_OLD, "compose_missing", "Docker Compose isn't installed"),
    (NO_FILE, "compose_invalid", "compose.yaml"),
    (NO_SERVICE, "unknown_service", "no such service: cache"),
    (UNHEALTHY, "unhealthy", "its-x-db-1 is unhealthy"),
    (EXITED, "unhealthy", "its-x-browser-1 exited (1)"),
    ("something else went wrong\nat the end", "failed", "at the end"),
    ("", "failed", "exit 1"),
])
def test_r14_a_failed_start_says_what_is_wrong(output, kind, says):
    error = explain(1, output)
    assert error.kind == kind and says in error.message and error.message.startswith("the gate's containers didn't start: ")


def test_r14_the_message_for_a_missing_docker_tells_the_lead_what_to_do():
    assert explain(1, NOT_RUNNING).message == (
        "the gate's containers didn't start: Docker isn't running (start Docker, then run this again); the checks "
        "that need them were not run")
    assert explain(1, NO_COMPOSE).message == (
        "the gate's containers didn't start: Docker Compose isn't installed (`docker compose version` should print "
        "a version); the checks that need them were not run")


# --- starting and stopping, with Docker's part played ----------------------------------------------------------------

class Docker:
    """Plays Docker: answers each command from `answers` (by the compose subcommand) and keeps what was run."""

    def __init__(self, **answers: object) -> None:
        self.answers = {"up": (0, ""), "ps": (0, PS), "down": (0, ""), **answers}
        self.ran: list[tuple[list[str], Path, dict[str, str], float]] = []

    def __call__(self, argv: list[str], cwd: Path, env: dict[str, str], timeout: float) -> tuple[int, str]:
        self.ran.append((argv, cwd, env, timeout))
        answer = self.answers[argv[6]]
        if isinstance(answer, BaseException):
            raise answer
        return answer  # type: ignore[return-value]

    @property
    def commands(self) -> list[list[str]]:
        return [argv[6:] for argv, *_ in self.ran]


def _compose(docker: Docker, tmp_path: Path, *start: str) -> Compose:
    (tmp_path / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    return Compose(tmp_path, Services("compose.yaml", start or ("db",)), "its-streak-ab12", run=docker,
                   environment={"PATH": "/bin", "DB_PORT": "5432"})


def test_r12_up_starts_the_named_services_waits_for_health_and_gives_their_ports(tmp_path):
    docker = Docker()
    assert _compose(docker, tmp_path, "db", "browser").up(timeout=90) == [BROWSER_PORT, DB_PORT]
    assert docker.commands == [["up", "-d", "--wait", "--wait-timeout", "90", "db", "browser"], ["ps", "--format", "json"]]
    argv, cwd, env, timeout = docker.ran[0]
    assert argv[:6] == ["docker", "compose", "-f", "compose.yaml", "-p", "its-streak-ab12"] and cwd == tmp_path
    assert env == {"PATH": "/bin", "DB_PORT": "0", "BROWSER_PORT": "0"}  # a free port, whatever the lead's shell says
    assert timeout == 120  # Docker's own wait, and a little longer for Docker to say so


def test_r12_only_the_started_services_ports_are_given(tmp_path):
    assert _compose(Docker(), tmp_path, "db").up() == [DB_PORT]


@pytest.mark.parametrize("answer, kind", [
    ((1, NOT_RUNNING), "docker_not_running"), ((1, UNHEALTHY), "unhealthy"), ((1, NO_SERVICE), "unknown_service"),
    ((17, "boom"), "failed"),
])
def test_r14_up_that_fails_raises_what_docker_said(tmp_path, answer, kind):
    docker = Docker(up=answer)
    with pytest.raises(ServiceError) as caught:
        _compose(docker, tmp_path).up()
    assert caught.value.kind == kind and docker.commands[-1][0] == "up"  # no ports are asked for after a failed start


def test_r14_docker_not_installed_is_its_own_clear_failure(tmp_path):
    with pytest.raises(ServiceError) as caught:
        _compose(Docker(up=FileNotFoundError("docker")), tmp_path).up()
    assert caught.value.kind == "docker_missing" and caught.value.message == (
        "the gate's containers didn't start: Docker isn't installed (`docker` isn't on PATH); the checks that need "
        "them were not run")


def test_r14_a_start_docker_never_answers_is_a_timeout(tmp_path):
    with pytest.raises(ServiceError) as caught:
        _compose(Docker(up=subprocess.TimeoutExpired("docker", 120)), tmp_path).up(timeout=90)
    assert caught.value.kind == "timeout" and "weren't healthy within 90 seconds" in caught.value.message


def test_r12_a_started_service_with_no_port_to_reach_is_a_failure(tmp_path):
    with pytest.raises(ServiceError) as caught:
        _compose(Docker(ps=(0, json.dumps(BROWSER))), tmp_path, "db").up()
    assert caught.value.kind == "no_port" and "db publishes no port" in caught.value.message


@pytest.mark.parametrize("answer", [(1, "ps broke"), FileNotFoundError("docker"), subprocess.TimeoutExpired("docker", 30)])
def test_r12_ports_that_cant_be_read_are_a_failure(tmp_path, answer):
    with pytest.raises(ServiceError) as caught:
        _compose(Docker(ps=answer), tmp_path).up()
    assert caught.value.kind in ("failed", "docker_missing", "timeout")


def test_r12_down_removes_the_containers_their_volumes_and_any_strays(tmp_path):
    docker = Docker()
    assert _compose(docker, tmp_path).down() is None
    assert docker.commands == [["down", "--volumes", "--remove-orphans", "--timeout", "5"]]
    assert docker.ran[0][0][:6] == ["docker", "compose", "-f", "compose.yaml", "-p", "its-streak-ab12"]


@pytest.mark.parametrize("answer, says", [
    ((1, "network its-streak-ab12_default has active endpoints"), "has active endpoints"),
    (FileNotFoundError("docker"), "Docker isn't installed"),
    (subprocess.TimeoutExpired("docker", 60), "60 seconds"),
])
def test_r12_down_never_raises_and_says_what_it_left_behind(tmp_path, answer, says):
    problem = _compose(Docker(down=answer), tmp_path).down()
    assert problem is not None and says in problem and "its-streak-ab12" in problem
    assert "docker compose -p its-streak-ab12 down --volumes" in problem  # how the lead removes them by hand


def test_r12_running_is_up_then_down_whatever_happens_between(tmp_path):
    docker = Docker()
    compose = _compose(docker, tmp_path)
    with pytest.raises(RuntimeError), compose.running() as ports:
        assert ports == [DB_PORT]
        raise RuntimeError("the checks blew up")
    assert [c[0] for c in docker.commands] == ["up", "ps", "down"]


def test_r12_running_tears_down_after_a_failed_start_too(tmp_path):
    docker = Docker(up=(1, UNHEALTHY))
    with pytest.raises(ServiceError), _compose(docker, tmp_path).running():
        pytest.fail("the checks must not run")
    assert [c[0] for c in docker.commands] == ["up", "down"]  # an unhealthy container is still a container


def test_r14_up_fails_before_calling_docker_when_the_compose_file_is_not_there(tmp_path):
    docker = Docker()
    one = _compose(docker, tmp_path)
    (tmp_path / "compose.yaml").unlink()
    with pytest.raises(ServiceError) as caught:
        one.up()
    assert caught.value.kind == "compose_invalid" and "the compose file compose.yaml isn't there" in str(caught.value)
    assert docker.commands == []


def test_r14_up_fails_the_same_way_when_the_compose_file_is_a_folder(tmp_path):
    docker = Docker()
    one = _compose(docker, tmp_path)
    (tmp_path / "compose.yaml").unlink()
    (tmp_path / "compose.yaml").mkdir()
    with pytest.raises(ServiceError) as caught:
        one.up()
    assert caught.value.kind == "compose_invalid" and docker.commands == []


# --- the real runner, on a command that isn't Docker ---------------------------------------------------------------

def test_r12_the_runner_gives_the_exit_code_and_everything_printed(tmp_path):
    import sys

    from idea_to_scaffold.services import run_process
    # Each line is flushed as it is printed: a pipe buffers stdout but not stderr, so the order would vary otherwise.
    code = ("import os, sys; print(os.getcwd(), flush=True); print(os.environ['WHO'], flush=True); "
            "print('to stderr', file=sys.stderr, flush=True); print(repr(sys.stdin.read())); sys.exit(3)")
    exit_code, output = run_process([sys.executable, "-c", code], tmp_path, {**os.environ, "WHO": "the lead"}, 60)
    lines = output.splitlines()
    assert exit_code == 3 and Path(lines[0]).resolve() == tmp_path.resolve()
    assert lines[1] == "the lead" and lines[2] == "to stderr" and lines[-1] == "''"  # nothing to read: it can't wait for input


def test_r12_the_runner_raises_for_a_missing_program_and_a_slow_one(tmp_path):
    import sys

    from idea_to_scaffold.services import run_process
    with pytest.raises(FileNotFoundError):
        run_process(["no-such-program-its"], tmp_path, dict(os.environ), 60)
    with pytest.raises(subprocess.TimeoutExpired):
        run_process([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path, dict(os.environ), 0.5)


def test_r12_compose_uses_the_leads_environment_unless_given_one(tmp_path, monkeypatch):
    monkeypatch.setenv("ITS_TEST_MARK", "here")
    (tmp_path / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    docker = Docker()
    Compose(tmp_path, Services("compose.yaml", ("db",)), "its-x", run=docker).up()
    assert docker.ran[0][2]["ITS_TEST_MARK"] == "here" and docker.ran[0][2]["DB_PORT"] == "0"


def test_r12_what_was_asked_for_and_what_was_found_cant_be_changed_in_place(tmp_path):
    import dataclasses
    with pytest.raises(dataclasses.FrozenInstanceError):
        Services("compose.yaml", ("db",)).start = ("other",)  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        DB_PORT.published = 1  # type: ignore[misc]
    (tmp_path / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    docker = Docker()
    named = Compose(folder=tmp_path, services=Services("compose.yaml", ("db",)), project="its-x", run=docker,
                    environment={})
    assert named.up() == [DB_PORT]
