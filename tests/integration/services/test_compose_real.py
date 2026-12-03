"""`services.Compose` against real Docker (R12, R14): start, reach, tear down, and each way a start fails."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import uuid
from pathlib import Path

import pytest

from idea_to_scaffold.containers import POSTGRES
from idea_to_scaffold.services import Compose, ServiceError, Services, project_name

from ..stacks.real import real_tools

pytestmark = real_tools

COMPOSE = f"""services:
  db:
    image: {POSTGRES.reference}
    environment: {{POSTGRES_USER: app, POSTGRES_PASSWORD: app, POSTGRES_DB: app}}
    ports: ["127.0.0.1:${{DB_PORT:-5432}}:5432"]
    healthcheck: {{test: ["CMD-SHELL", "pg_isready -U app -d app"], interval: 1s, timeout: 3s, retries: 60}}
  sick:
    image: {POSTGRES.reference}
    command: ["sleep", "600"]
    ports: ["127.0.0.1:${{SICK_PORT:-5433}}:5432"]
    healthcheck: {{test: ["CMD", "false"], interval: 1s, timeout: 1s, retries: 2}}
  hidden:
    image: {POSTGRES.reference}
    command: ["sleep", "600"]
"""


def _containers(project: str) -> list[str]:
    exe = shutil.which("docker")
    assert exe
    out = subprocess.run([exe, "ps", "-a", "--filter", f"label=com.docker.compose.project={project}", "--format",
                          "{{.Names}}"], capture_output=True, text=True, timeout=60)
    return [name for name in out.stdout.split("\n") if name]


def _docker(*args: str) -> subprocess.CompletedProcess:
    exe = shutil.which("docker")
    assert exe
    return subprocess.run([exe, *args], capture_output=True, text=True, timeout=60)


def _volume_of(container: str) -> str:
    """The volume a container keeps its data in (Postgres's image declares one)."""
    name = _docker("inspect", "-f", "{{range .Mounts}}{{.Name}}{{end}}", container).stdout.strip()
    assert name and _docker("volume", "inspect", name).returncode == 0
    return name


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "compose.yaml").write_text(COMPOSE)
    return tmp_path


@pytest.fixture
def compose(folder: Path):
    """Makes a Compose for the named services, each under a project of its own, and removes them all afterwards."""
    made: list[Compose] = []

    def make(*start: str, file: str = "compose.yaml", environment: dict[str, str] | None = None) -> Compose:
        one = Compose(folder, Services(file, start), project_name("streak", uuid.uuid4().hex[:8]),
                      environment=environment)
        made.append(one)
        return one
    yield make
    for one in made:
        Compose(folder, Services("compose.yaml", ("db",)), one.project).down()


def test_r12_real_up_gives_a_port_the_database_answers_on_and_down_leaves_nothing(compose):
    one = compose("db")
    ports = one.up()
    assert [(p.service, p.target, p.host) for p in ports] == [("db", 5432, "127.0.0.1")] and ports[0].published != 5432
    with socket.create_connection(("127.0.0.1", ports[0].published), timeout=5):
        pass
    assert _containers(one.project) == [f"{one.project}-db-1"]
    volume = _volume_of(f"{one.project}-db-1")
    assert one.down() is None
    assert _containers(one.project) == [] and _docker("volume", "inspect", volume).returncode != 0
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", ports[0].published), timeout=2)


def test_r12_real_two_runs_at_once_get_a_database_each(compose):
    first, second = compose("db"), compose("db")
    a, b = first.up(), second.up()
    assert a[0].published != b[0].published and first.project != second.project
    assert first.down() is None
    with socket.create_connection(("127.0.0.1", b[0].published), timeout=5):  # the other run's is untouched
        pass


def test_r12_real_running_tears_down_when_the_block_raises(compose):
    one = compose("db")
    with pytest.raises(RuntimeError), one.running():
        assert _containers(one.project)
        raise RuntimeError("the checks blew up")
    assert _containers(one.project) == [] and one.left_behind is None


def test_r14_real_a_service_that_never_gets_healthy_fails_and_is_removed(compose):
    one = compose("sick")
    with pytest.raises(ServiceError) as caught, one.running(timeout=60):
        pytest.fail("the checks must not run")
    assert caught.value.kind == "unhealthy" and "is unhealthy" in caught.value.message, caught.value.message
    assert _containers(one.project) == []


def test_r12_real_a_started_service_that_publishes_no_port_fails(compose):
    with pytest.raises(ServiceError) as caught:
        compose("hidden").up()
    assert caught.value.kind == "no_port" and "hidden publishes no port" in caught.value.message


def test_r14_real_a_service_the_compose_file_doesnt_have_fails_by_name(compose):
    with pytest.raises(ServiceError) as caught:
        compose("cache").up()
    assert caught.value.kind == "unknown_service" and "no such service: cache" in caught.value.message


def test_r14_real_a_missing_compose_file_fails_and_names_it(compose):
    with pytest.raises(ServiceError) as caught:
        compose("db", file="nope.yaml").up()
    assert caught.value.kind == "compose_invalid" and "nope.yaml" in caught.value.message


def test_r14_real_docker_not_running_fails_and_says_so(compose, tmp_path):
    environment = {**os.environ, "DOCKER_HOST": f"unix://{tmp_path}/no-docker.sock"}
    one = compose("db", environment=environment)
    with pytest.raises(ServiceError) as caught:
        one.up()
    assert caught.value.kind == "docker_not_running" and "Docker isn't running" in caught.value.message
    assert "may still be running" in (one.down() or "")  # and teardown says it couldn't check


def test_r14_real_docker_not_installed_fails_and_says_so(compose, tmp_path):
    one = compose("db", environment={"PATH": str(tmp_path)})
    with pytest.raises(ServiceError) as caught:
        one.up()
    assert caught.value.kind == "docker_missing" and "Docker isn't installed" in caught.value.message
    assert "Docker isn't installed" in (one.down() or "")
