"""The containers a gate run starts beside the code it checks (R12, R14): a database, a browser.

`package.yaml` names them, under `gate` (so the integration branch's copy decides, like every gate setting):

    gate:
      services:
        compose: compose.yaml   # the compose file, from the repository root; this is the default
        start: [db]             # the compose services a gate run starts, and waits for

`migrate` is optional: a command the gate runs once the services are healthy and before any check, as a check of
its own named `migrate` (R13). Every gate run has containers and volumes of its own, removed afterwards, so the
database it finds is always empty, and after `migrate` it has the schema of the code being checked:

        migrate: {command: "uv run alembic upgrade head", folder: apps/api}   # or just the command

`acceptance` is optional: the services of `start` that only the held-out tests use, such as the browser they drive.
A run that doesn't run the held-out tests (`its done`, and a land or gate run with none to run) doesn't start them
(`Services.for_run`), so an agent's machine needs no browser image to finish an item:

        start: [db, browser]
        acceptance: [browser]

`Compose` runs Docker Compose for one gate run: `up` starts the services under a project name of the run's own
and returns when each is healthy, with the ports they publish; `down` removes the containers and their volumes.
Each service is asked for any free port (`DB_PORT=0` for a service named `db`: the scaffold's compose file reads
it), so two gate runs never want the same one.

When the containers don't start, the gate's check fails and says why (`explain`): Docker missing or not running
is a failure with its own message, never a skip.

`parse_services`, `read_ports` and `explain` are pure and never raise, whatever they are given. Only `Compose`
runs anything, through the `run` it is given (`run_process` by default), so the tests can play Docker's part.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from .components import clean_path

SETTINGS = ("compose", "start", "acceptance", "migrate")
MIGRATE_SETTINGS = ("command", "folder")
MIGRATE = "migrate"  # the name of the gate's check that brings the empty database to the schema
DEFAULT_COMPOSE = "compose.yaml"
_SERVICE = re.compile(r"[a-z0-9][a-z0-9_-]*", re.ASCII)
UP_TIMEOUT = 300.0    # seconds for every service to be healthy: a first run pulls and builds the images
DOWN_TIMEOUT = 60.0
PS_TIMEOUT = 30.0
GRACE = 30.0          # how much longer than Docker's own wait `its` waits for Docker to answer

# The failures in which Docker created nothing, so there is nothing to remove afterwards.
NOTHING_STARTED = frozenset({"docker_missing", "docker_not_running", "compose_missing", "compose_invalid"})
LOOPBACK = "127.0.0.1"  # where the compose file publishes each port: the local machine only
CHECK = "services"      # the name of the gate's check that the containers started

Run = Callable[[list[str], Path, dict[str, str], float], tuple[int, str]]


@dataclass(frozen=True)
class Migrate:
    command: str       # what brings an empty database to the schema the code expects
    folder: str = ""   # where it runs, as a component's path is written; "" for the package root


@dataclass(frozen=True)
class Services:
    compose: str             # the compose file, from the repository root
    start: tuple[str, ...]   # the compose services to start, in the order written
    migrate: Migrate | None = None  # run once the services are healthy, before any check
    acceptance: tuple[str, ...] = ()  # the ones of `start` only the held-out tests use (a browser)

    def for_run(self, acceptance: bool) -> Services | None:
        """The services a run starts: all of them when it runs the held-out tests, and otherwise the ones the other
        checks use. None when that leaves nothing to start. `its done` never runs the held-out tests, so it never
        builds or waits for a browser."""
        if acceptance or not self.acceptance:
            return self
        start = tuple(name for name in self.start if name not in self.acceptance)
        return replace(self, start=start) if start else None


@dataclass(frozen=True)
class Port:
    service: str
    target: int      # the port inside the container
    host: str        # the address it is published on
    published: int   # the port on that address


class ServiceError(Exception):
    """The containers didn't start. `kind` is one of docker_missing, docker_not_running, compose_missing,
    compose_invalid, unknown_service, unhealthy, timeout, no_port, failed."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


def _kind(value: object) -> str:
    return type(value).__name__


def parse_services(written: object) -> tuple[Services | None, list[str]]:
    """What `gate.services` asks for, beside what is wrong with it. One that isn't well formed starts nothing."""
    if written is None:
        return None, []
    if not isinstance(written, dict):
        return None, [f"gate.services must be a mapping ({', '.join(SETTINGS)}), not {_kind(written)}"]
    problems = [f"gate.services.{key} isn't a setting ({', '.join(SETTINGS)})" for key in written if key not in SETTINGS]
    file = written.get("compose", DEFAULT_COMPOSE)
    compose, why = clean_path(file)
    if why:
        problems.append(f"gate.services.compose {why}")
    start = written.get("start")
    names: list[str] = []
    if start is None or start == []:
        problems.append("gate.services.start is required: the compose services a gate run starts")
    elif not isinstance(start, list):
        problems.append(f"gate.services.start must be a list of service names, not {_kind(start)}")
    else:
        for name in start:
            if not isinstance(name, str) or not _SERVICE.fullmatch(name):
                problems.append(f"gate.services.start: {name!r} isn't a service name (letters, digits, - and _)")
            elif name in names:
                problems.append(f"gate.services.start names {name} twice")
            else:
                names.append(name)
    only, wrong = parse_acceptance(written.get("acceptance"), names)
    problems += wrong
    migrate, wrong = parse_migrate(written.get("migrate"))
    problems += wrong
    return (None, problems) if problems else (Services(compose, tuple(names), migrate, only), [])


def parse_acceptance(written: object, start: Sequence[str]) -> tuple[tuple[str, ...], list[str]]:
    """`gate.services.acceptance`: the services of `start` that only the held-out tests use."""
    where = "gate.services.acceptance"
    if written is None:
        return (), []
    if not isinstance(written, list):
        return (), [f"{where} must be a list of service names, not {_kind(written)}"]
    names: list[str] = []
    problems: list[str] = []
    for name in written:
        if not isinstance(name, str) or name not in start:
            problems.append(f"{where}: {name!r} isn't one of gate.services.start")
        elif name in names:
            problems.append(f"{where} names {name} twice")
        else:
            names.append(name)
    return (() if problems else tuple(names)), problems


def parse_migrate(written: object) -> tuple[Migrate | None, list[str]]:
    """`gate.services.migrate`: a command, or a mapping with the command and the folder it runs in."""
    where = "gate.services.migrate"
    if written is None:
        return None, []
    if isinstance(written, str):
        written = {"command": written}
    if not isinstance(written, dict):
        return None, [f"{where} must be a command, or a mapping ({', '.join(MIGRATE_SETTINGS)}), not {_kind(written)}"]
    problems = [f"{where}.{key} isn't a setting ({', '.join(MIGRATE_SETTINGS)})"
                for key in written if key not in MIGRATE_SETTINGS]
    command = written.get("command")
    if not isinstance(command, str) or not command.strip():
        problems.append(f"{where}.command is required: the command that migrates the database")
    elif "\n" in command or "\r" in command:
        problems.append(f"{where}.command must be one line")
    folder = ""
    if written.get("folder") is not None:
        folder, why = clean_path(written["folder"])
        if why:
            problems.append(f"{where}.folder {why}")
    if problems or not isinstance(command, str):
        return None, problems
    return Migrate(command.strip(), folder), []


def compose_command(file: str, project: str, *args: str) -> list[str]:
    return ["docker", "compose", "-f", file, "-p", project, *args]


def project_name(slug: str, token: str) -> str:
    """A compose project name for one gate run: the package's slug, as far as Docker takes it, and the run's
    `token`, which keeps two runs of one package apart."""
    words = re.findall(r"[a-z0-9]+", slug.lower())
    kept = "-".join(words)[:40].strip("-")
    return f"its-{kept}-{token}" if kept else f"its-{token}"


def port_variables(start: Sequence[str]) -> dict[str, str]:
    """`<SERVICE>_PORT=0` for each service: a compose file that publishes `${DB_PORT:-5432}` then takes a free port."""
    return {f"{name.upper().replace('-', '_')}_PORT": "0" for name in start}


def check_variables(ports: Sequence[Port]) -> dict[str, str]:
    """What the checks are told about the containers: `<SERVICE>_HOST` and `<SERVICE>_PORT` for each service, from
    the first port it publishes (`DB_HOST=127.0.0.1`, `DB_PORT=49153`). The names are the ones the compose file
    reads, so code that reads `DB_PORT` finds the database in a gate run and on a developer's machine alike."""
    out: dict[str, str] = {}
    for port in ports:
        name = port.service.upper().replace("-", "_")
        if f"{name}_PORT" not in out:
            out[f"{name}_HOST"] = LOOPBACK
            out[f"{name}_PORT"] = str(port.published)
    return out


def _uses(service: object) -> list[str]:
    """The services one service can't be started without: those it depends on or links to, in the list and the
    mapping form, and the one in the same file it extends (its `build` may be that one's)."""
    if not isinstance(service, dict):
        return []
    named: list[object] = []
    for key in ("depends_on", "links"):
        written = service.get(key)
        if isinstance(written, dict):
            named += list(written)
        elif isinstance(written, list):
            named += [entry.partition(":")[0] if isinstance(entry, str) else entry for entry in written]
    extended = service.get("extends")
    if isinstance(extended, dict):
        extended = None if "file" in extended else extended.get("service")
    return [name for name in [*named, extended] if isinstance(name, str)]


def needed(described: Mapping[str, object], start: Sequence[str]) -> set[str]:
    """The services `docker compose up <start>` makes containers from: the ones named, and every service one of
    them uses (`_uses`), and so on from those. A name the file doesn't describe is left out."""
    found: set[str] = set()
    waiting = list(start)
    while waiting:
        name = waiting.pop()
        if name in described and name not in found:
            found.add(name)
            waiting += _uses(described[name])
    return found


def build_folders(text: str | None, start: Sequence[str] | None = None) -> list[str]:
    """The folders a compose file builds images from (`build: ./containers/browser`, or `build: {context: ...}`),
    from the compose file's own folder, sorted. With `start`, only the folders of the services that starting those
    makes containers from (`needed`): another service in the file, the app's own say, builds from folders the gate
    never uses. A context that isn't a folder inside the repository (a URL, an absolute path, one that climbs out)
    is left out, and so is everything in a file that isn't a compose file."""
    try:
        data = yaml.safe_load(text or "")
    except yaml.YAMLError:
        return []
    described = data.get("services") if isinstance(data, dict) else None
    if not isinstance(described, dict):
        return []
    used = set(described) if start is None else needed(described, start)
    found: set[str] = set()
    for name, service in described.items():
        build = service.get("build") if name in used and isinstance(service, dict) else None
        context = build.get("context", ".") if isinstance(build, dict) else build
        if not isinstance(context, str) or "://" in context or context.startswith(("/", "~")) or "\\" in context:
            continue
        folder = posixpath.normpath(context)
        if folder != ".." and not folder.startswith("../"):
            found.add(folder)
    return sorted(found)


def protects(services: Services, compose_text: str | None, path: str) -> bool:
    """Is `path` (from the repository root) part of what the gate's containers are made from: the compose file, or
    a file in a folder that a service the gate starts builds its image from? `compose_text` is the integration
    branch's copy of the file."""
    if path == services.compose:
        return True
    base = posixpath.dirname(services.compose)
    for folder in build_folders(compose_text, services.start):
        root = posixpath.normpath(posixpath.join(base, folder))
        if root == "." or path == root or path.startswith(root + "/"):
            return True
    return False


def failed_check(error: ServiceError, services: Services) -> dict[str, object]:
    """The gate's result when the containers didn't start: a check named `services` that failed, and says why."""
    command = " ".join(compose_command(services.compose, "its-<run>", "up", "-d", "--wait", *services.start))
    return {"name": CHECK, "command": command, "exit_code": 1, "passed": False, "kind": error.kind,
            "output": f"[its] {error}"}


def _number(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def read_ports(output: str) -> list[Port]:
    """The published ports in what `docker compose ps --format json` printed: one record a line, or, from older
    releases, one array. Anything else has none."""
    records: list[object] = []
    try:
        whole = json.loads(output)
        records = whole if isinstance(whole, list) else [whole]
    except ValueError:
        for line in output.splitlines():
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
    ports = []
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("Service"), str):
            continue
        publishers = record.get("Publishers")
        for entry in publishers if isinstance(publishers, list) else []:
            if not isinstance(entry, dict):
                continue
            target, published = _number(entry.get("TargetPort")), _number(entry.get("PublishedPort"))
            if target > 0 and published > 0:
                ports.append(Port(record["Service"], target, str(entry.get("URL") or ""), published))
    return ports


NOT_RUN = "the checks that need them were not run"
_NOT_RUNNING = re.compile(r"cannot connect to the docker daemon|failed to connect to the docker api", re.I)
_NO_COMPOSE = re.compile(r"unknown command: docker compose|'compose' is not a docker command", re.I)
_INVALID = re.compile(r"^.*(?:compose file .* is invalid|no configuration file provided).*$", re.I | re.M)
_NO_SERVICE = re.compile(r"^no such service: .*$", re.I | re.M)
_UNHEALTHY = re.compile(r"^.*(?:container \S+ is unhealthy|container \S+ exited \(\d+\)|dependency failed to start).*$",
                        re.I | re.M)


def _failure(kind: str, what: str) -> ServiceError:
    return ServiceError(kind, f"the gate's containers didn't start: {what}; {NOT_RUN}")


def explain(exit_code: int, output: str) -> ServiceError:
    """What a failed `docker compose up` means, from what Docker printed."""
    if _NOT_RUNNING.search(output):
        return _failure("docker_not_running", "Docker isn't running (start Docker, then run this again)")
    if _NO_COMPOSE.search(output):
        return _failure("compose_missing",
                        "Docker Compose isn't installed (`docker compose version` should print a version)")
    for kind, pattern in (("compose_invalid", _INVALID), ("unknown_service", _NO_SERVICE), ("unhealthy", _UNHEALTHY)):
        found = pattern.search(output)
        if found:
            return _failure(kind, found.group(0).strip())
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return _failure("failed", f"docker compose up ended with exit {exit_code}" + (f": {lines[-1]}" if lines else ""))


MISSING = "Docker isn't installed (`docker` isn't on PATH)"


def run_process(argv: list[str], cwd: Path, env: dict[str, str], timeout: float) -> tuple[int, str]:
    """Run a command and give (its exit code, what it printed). Raises FileNotFoundError and TimeoutExpired."""
    done = subprocess.run(argv, cwd=cwd, env=env, timeout=timeout, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.returncode, done.stdout


class Compose:
    """Docker Compose for one gate run: `services` of the compose file in `folder`, under `project`."""

    def __init__(self, folder: Path, services: Services, project: str, *, run: Run = run_process,
                 environment: Mapping[str, str] | None = None) -> None:
        self.folder = folder
        self.services = services
        self.project = project
        self._run = run
        base = os.environ if environment is None else environment
        self._env = {**base, **port_variables(services.start)}

    def _compose(self, timeout: float, *args: str) -> tuple[int, str]:
        return self._run(compose_command(self.services.compose, self.project, *args), self.folder, self._env, timeout)

    def up(self, timeout: float = UP_TIMEOUT) -> list[Port]:
        """Start the services and wait until each is healthy. Returns the ports they publish; raises ServiceError."""
        wait = str(int(timeout))
        if not (self.folder / self.services.compose).is_file():  # Docker's own wording for this varies by version
            raise _failure("compose_invalid", f"the compose file {self.services.compose} isn't there")
        try:
            code, output = self._compose(timeout + GRACE, "up", "-d", "--wait", "--wait-timeout", wait,
                                         *self.services.start)
            if code != 0:
                raise explain(code, output)
            code, output = self._compose(PS_TIMEOUT, "ps", "--format", "json")
        except FileNotFoundError:
            raise _failure("docker_missing", MISSING) from None
        except subprocess.TimeoutExpired:
            raise _failure("timeout", f"they weren't healthy within {wait} seconds") from None
        if code != 0:
            raise explain(code, output)
        ports = [port for port in read_ports(output) if port.service in self.services.start]
        for name in self.services.start:
            if not any(port.service == name for port in ports):
                raise _failure("no_port", f"{name} publishes no port, so no check could reach it")
        return ports

    def down(self, timeout: float = DOWN_TIMEOUT) -> str | None:
        """Remove the run's containers, networks and volumes. Never raises: returns what went wrong, or None."""
        try:
            code, output = self._compose(timeout, "down", "--volumes", "--remove-orphans", "--timeout", "5")
            why = "" if code == 0 else (output.strip().splitlines() or [f"exit {code}"])[-1]
        except FileNotFoundError:
            why = MISSING
        except subprocess.TimeoutExpired:
            why = f"Docker didn't answer within {int(timeout)} seconds"
        if not why:
            return None
        return (f"the gate's containers ({self.project}) may still be running: {why}. Remove them with "
                f"`docker compose -p {self.project} down --volumes`")

    @contextmanager
    def running(self, timeout: float = UP_TIMEOUT) -> Iterator[list[Port]]:
        """The services, started and healthy, for the length of the block; removed after it, however it ends."""
        try:
            yield self.up(timeout)
        finally:
            self.left_behind = self.down()

    left_behind: str | None = None  # what `running`'s teardown couldn't remove, for the caller to report
