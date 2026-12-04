"""The programs the gate starts for the held-out tests: `gate.app` (R9).

End-to-end tests drive a running app. `gate.app` names the programs that make it up (typically the API and the web
app), each with the command that starts it, the folder it runs in and the address that answers once it is ready:

    gate:
      app:
        api: {command: "uv run python -m app", folder: apps/api, ready: "http://127.0.0.1:8000/health"}
        web: {command: "pnpm exec vite --port 5173 --strictPort", folder: apps/web, ready: "http://127.0.0.1:5173/"}

The gate starts them, in the order written, in the sandbox of the held-out check, waits for each to answer, runs the
tests and stops them (`launcher.py`). Only the held-out check gets them: no other check starts the app.

`ready` is an address on this machine. The programs run in the check's sandbox, whose network is its own loopback
and the gate's containers, so nothing else could answer.

Everything here is pure: it reads what package.yaml says.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from .components import clean_path

SETTINGS = ("command", "folder", "ready", "wait")
HOSTS = ("127.0.0.1", "localhost")
WAIT = 60.0        # seconds a program has to answer at `ready`, unless it says otherwise
MAX_WAIT = 600.0
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*", re.ASCII)


@dataclass(frozen=True)
class Program:
    name: str
    command: str        # what starts it; it keeps running until the gate stops it
    ready: str          # the address that answers once it can be used
    folder: str = ""    # where it runs, as a component's path is written; "" for the package root
    wait: float = WAIT  # seconds it has to answer


def _kind(value: object) -> str:
    return type(value).__name__


def ready_problem(value: object) -> str | None:
    """What is wrong with a `ready` address, or None: it is http, on this machine, and names its port."""
    if not isinstance(value, str) or not value.strip():
        return "is required: the address that answers once the program is ready, such as http://127.0.0.1:8000/health"
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return f"{value!r} isn't an address"
    if parts.scheme != "http":
        return f"{value!r} must start with http://"
    if parts.hostname not in HOSTS:
        return f"{value!r} must be on this machine ({' or '.join(HOSTS)}): the program runs in the check's sandbox"
    if port is None:
        return f"{value!r} must name the port"
    if parts.username is not None or parts.password is not None:
        return f"{value!r} mustn't hold a user name or a password"
    return None


def wait_problem(value: object) -> str | None:
    """What is wrong with a `wait`, or None: a number of seconds from 1 to MAX_WAIT."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"must be a number of seconds, not {_kind(value)}"
    if not 1 <= value <= MAX_WAIT:
        return f"must be from 1 to {MAX_WAIT:g} seconds, not {value:g}"
    return None


def parse_program(name: object, written: object) -> tuple[Program | None, list[str]]:
    """One entry of `gate.app`, beside what is wrong with it."""
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return None, [f"gate.app: {name!r} isn't a program's name (letters, digits, - and _)"]
    where = f"gate.app.{name}"
    if not isinstance(written, dict):
        return None, [f"{where} must be a mapping ({', '.join(SETTINGS)}), not {_kind(written)}"]
    problems = [f"{where}.{key} isn't a setting ({', '.join(SETTINGS)})" for key in written if key not in SETTINGS]
    command = written.get("command")
    if not isinstance(command, str) or not command.strip():
        problems.append(f"{where}.command is required: what starts the program")
    folder, why = clean_path(written["folder"]) if written.get("folder") not in (None, "") else ("", "")
    if why:
        problems.append(f"{where}.folder {why}")
    wrong = ready_problem(written.get("ready"))
    if wrong:
        problems.append(f"{where}.ready {wrong}")
    wait = written.get("wait", WAIT)
    wrong = wait_problem(wait)
    if wrong:
        problems.append(f"{where}.wait {wrong}")
    if problems:
        return None, problems
    assert isinstance(command, str) and isinstance(wait, (int, float))  # mutation: ok, for the type checker
    return Program(name, command.strip(), str(written["ready"]).strip(), folder, float(wait)), []


def parse_app(written: object) -> tuple[tuple[Program, ...], list[str]]:
    """What `gate.app` asks for, in the order written, beside what is wrong with it. One that isn't well formed
    starts nothing."""
    if written is None:
        return (), []
    if not isinstance(written, dict):
        return (), [f"gate.app must be a mapping of programs (name: {{{', '.join(SETTINGS)}}}), not {_kind(written)}"]
    programs: list[Program] = []
    problems: list[str] = []
    for name, entry in written.items():
        program, wrong = parse_program(name, entry)
        problems += wrong
        if program is not None:
            programs.append(program)
    return ((), problems) if problems else (tuple(programs), [])
