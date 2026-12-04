"""Start the app, wait until it answers, run the held-out tests, stop the app (R9).

The gate runs this file as a program, in place of the held-out check's command and in that check's sandbox, when
`gate.app` names programs (`apps.py`). `ITS_APP` says what to do, as JSON:

    {"programs": [{"name": "api", "command": "...", "cwd": "/tree/apps/api", "ready": "http://127.0.0.1:8000/health",
                   "wait": 60}],
     "command": "cd e2e && pnpm exec playwright test /tmp/its-held-out-x",
     "wrap": null}

Each program is started in the order written, in a process group of its own, and has `wait` seconds to answer at
`ready` with a success. Then the command runs, and its exit code is this program's. Whatever happens, every program
is stopped before this one ends: its whole group, so nothing a program started is left running.

A program doesn't get the test runner's variables or `its` own (`program_env`), and what it prints goes to a file of
its own, shown when it didn't get ready or the tests failed. `wrap` is the argv of a nested sandbox (`sandbox.prefix`)
that also hides the held-out tests and the runner's report from it: the app is the code under test.

Exit codes: the command's own; NOT_READY when a program didn't answer in time or ended first; BAD_SETTINGS when
`ITS_APP` can't be read or a program's folder isn't there.

This file uses the standard library only, and no other module of `its`: it runs with `python -I`, in a sandbox where
`its` may not be importable.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

VARIABLE = "ITS_APP"
NOT_READY = 69      # a program didn't answer at its address in time, or ended before it did
BAD_SETTINGS = 78   # ITS_APP isn't what the gate writes, or a program's folder isn't in the tree
POLL = 0.2          # seconds between two tries of an address
ANSWER = 2.0        # seconds one try waits for an answer
STOP_POLL = 0.05    # seconds between looks at whether the programs asked to stop are gone
GRACE = 2.0         # seconds a program has to end after TERM, before KILL: less than a timed-out check gets
SHOWN = 40          # lines of a program's output shown when it matters
# What a program mustn't inherit: the runner's variables would have its report written by the code under test.
DROP = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "NODE_OPTIONS", "NODE_PATH")
DROP_PREFIXES = ("PYTEST_", "PLAYWRIGHT_", "ITS_")
SANDBOX = ("ITS_SANDBOX_UNSHARE", "ITS_SANDBOX_SETPRIV", "ITS_SANDBOX_PYTHON", "ITS_SANDBOX_LOOPBACK")

Say = Callable[[str], None]


def parse(text: object) -> dict[str, Any] | None:
    """What `ITS_APP` asks for, or None when it isn't what the gate writes."""
    if not isinstance(text, str):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("command"), str) or not data["command"].strip():
        return None
    programs = data.get("programs")
    if not isinstance(programs, list) or not programs:
        return None
    for program in programs:
        if not isinstance(program, dict):
            return None
        if not all(isinstance(program.get(key), str) and program[key] for key in ("name", "command", "cwd", "ready")):
            return None
        wait = program.get("wait")
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) or wait <= 0:
            return None
    wrap = data.get("wrap")
    if wrap is not None and not (isinstance(wrap, list) and wrap and all(isinstance(part, str) for part in wrap)):
        return None
    return {"programs": programs, "command": data["command"], "wrap": wrap}


def program_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment a program starts with: the check's, without the test runner's variables and `its` own."""
    return {key: value for key, value in environ.items()
            if key not in DROP and not key.startswith(DROP_PREFIXES)}


def start(program: Mapping[str, Any], environ: Mapping[str, str], wrap: list[str] | None,
          log: Path) -> subprocess.Popen[bytes]:
    """Start one program in a process group of its own, its output in `log`. Raises OSError."""
    env = program_env(environ)
    windows = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}  # mutation: ok, Windows only
    group: dict[str, Any] = windows if os.name == "nt" else {"start_new_session": True}
    with log.open("wb") as sink:
        if wrap is not None:  # the nested sandbox runs the command it is given in the environment
            env.update({key: environ[key] for key in SANDBOX if key in environ})
            env.update({"ITS_SANDBOX_COMMAND": program["command"], "ITS_SANDBOX_UID": str(os.getuid()),
                        "ITS_SANDBOX_GID": str(os.getgid())})
            return subprocess.Popen(wrap, cwd=program["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=sink,
                                    stderr=subprocess.STDOUT, **group)
        return subprocess.Popen(program["command"], shell=True, cwd=program["cwd"], env=env,
                                stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT, **group)


def answer(url: str, timeout: float = ANSWER) -> str | None:
    """None when `url` answers with a success, else why it isn't ready yet. No proxy is asked: the address is on
    this machine."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout):
            return None
    except urllib.error.HTTPError as exc:
        return f"it answered {exc.code}"
    except (OSError, ValueError) as exc:  # URLError is an OSError: refused, reset, timed out
        reason = getattr(exc, "reason", None)
        return str(reason or exc) or type(exc).__name__


def wait_ready(program: Mapping[str, Any], proc: subprocess.Popen[bytes], ask: Callable[[str], str | None] = answer,
               clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> str | None:
    """None once `program` answers at its address, else why it never did: it ended, or its time ran out."""
    name, url, wait = program["name"], program["ready"], float(program["wait"])
    end = clock() + wait
    while True:
        code = proc.poll()
        if code is not None:
            return f"{name} ended before it was ready (exit code {code})"
        why = ask(url)
        if why is None:
            return None
        if clock() >= end:
            return f"{name} didn't answer at {url} within {wait:g} s ({why})"
        sleep(POLL)


def stop(procs: list[subprocess.Popen[bytes]]) -> None:
    """Stop every program and what it started: TERM to each group, KILL to what is still there after GRACE. A group
    is waited for until nothing is left of it, not only its shell: a dev server asked to stop removes its lock and
    closes its port, and killing it the moment its shell is gone would leave both for the next run to trip on."""
    if os.name == "nt":
        for proc in procs:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=False)  # mutation: ok, Windows only
            proc.wait()
        return
    for proc in procs:
        _signal(proc, signal.SIGTERM)
    end = time.monotonic() + GRACE
    while _left(procs) and time.monotonic() < end:
        time.sleep(STOP_POLL)
    for proc in procs:
        _signal(proc, signal.SIGKILL)
        proc.wait()


def _left(procs: list[subprocess.Popen[bytes]]) -> bool:
    """Whether anything is left of the programs' process groups. What has ended is collected first, the programs'
    own shells and whatever this process was left to collect (in a sandbox it is the first process, so it is handed
    everything a program started and left behind): until then an ended process still counts as one of its group."""
    try:
        while True:
            pid, status = os.waitpid(-1, os.WNOHANG)
            if pid == 0:
                break
            for proc in procs:
                if proc.pid == pid:
                    proc.returncode = os.waitstatus_to_exitcode(status)
    except ChildProcessError:
        pass
    for proc in procs:
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            continue
        except PermissionError:
            pass
        return True
    return False


def _signal(proc: subprocess.Popen[bytes], sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def tail(log: Path, lines: int = SHOWN) -> str:
    """The last `lines` lines a program wrote, or a note that it wrote nothing."""
    try:
        text = log.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n").rstrip("\n")
    except OSError:
        text = ""
    return "\n".join(text.split("\n")[-lines:]) if text else "(it printed nothing)"


def show(say: Say, name: str, log: Path) -> None:
    say(f"[its] app: what {name} printed:\n{tail(log)}")


def _say(text: str) -> None:
    print(text, flush=True)  # mutation: ok, flushed at exit all the same; this keeps it ahead of what follows


_starting: dict[str, int | None] = {"held": None}  # set while a program is being started: {"held": 0}, then the signal


def _ended(signum: int, frame: object) -> None:
    """Asked to end: leave at once, stopping the programs on the way, unless one is being started, which mustn't be
    lost between its start and the list of what to stop; then leave as soon as it is on the list."""
    if _starting["held"] is None:
        raise SystemExit(128 + signum)
    _starting["held"] = signum


def main(environ: Mapping[str, str] | None = None, say: Say = _say) -> int:
    environ = os.environ if environ is None else environ
    asked = parse(environ.get(VARIABLE))
    if asked is None:
        say(f"[its] app: {VARIABLE} isn't what the gate writes, so nothing was started")
        return BAD_SETTINGS
    if os.name != "nt":  # the gate ends a check that ran out of time with TERM: stop the programs on the way out
        signal.signal(signal.SIGTERM, _ended)
    procs: list[subprocess.Popen[bytes]] = []
    logs: list[tuple[str, Path]] = []
    # On Windows a program that is still ending can hold its log open: a folder that can't be removed just yet is
    # left behind, and the tests' exit code is still what the launcher ends with.
    with tempfile.TemporaryDirectory(prefix="its-app-", ignore_cleanup_errors=True) as folder:
        try:
            for program in asked["programs"]:
                name = program["name"]
                if not Path(program["cwd"]).is_dir():
                    say(f"[its] app: {name}'s folder {program['cwd']} isn't in the tree")
                    return BAD_SETTINGS
                log = Path(folder) / f"{len(logs)}.log"
                _starting["held"] = 0
                try:
                    procs.append(start(program, environ, asked["wrap"], log))
                except OSError as exc:
                    say(f"[its] app: {name} couldn't be started: {exc}")
                    return NOT_READY
                finally:
                    signum, _starting["held"] = _starting["held"], None
                if signum:
                    raise SystemExit(128 + signum)
                proc = procs[-1]
                logs.append((name, log))
                why = wait_ready(program, proc)
                if why is not None:
                    say(f"[its] app: {why}")
                    show(say, name, log)
                    return NOT_READY
            code = subprocess.run(asked["command"], shell=True, env=dict(environ), check=False).returncode
            if code != 0:
                for name, log in logs:
                    show(say, name, log)
            return code
        finally:
            stop(procs)


if __name__ == "__main__":
    sys.exit(main())
