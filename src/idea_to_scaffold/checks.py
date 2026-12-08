"""Running an item's checks, and reading what the test runner says it ran.

A check's exit code comes from the code under test, so on its own it proves little: `os._exit(0)` in a module the
tests import ends pytest during collection with status 0, and a `conftest.py` can set the session's exit status
after the tests fail. So when a check runs a test runner `its` knows (pytest, or Node's `node --test`: see
`stacks.py`), `run_check` asks the runner for a JUnit XML report, into a fresh temporary folder, and reads it back.
`result_findings` then compares the report with the exit code:

- `no_test_report`: the runner ran but wrote no report. It stopped before the end of the session.
- `failures_hidden`: the report has failed tests or errors, but the command exited 0.
- `no_tests_ran`: the report has no tests, or every test was skipped.
- `tests_skipped`: tests the item's Verify ran, or tests in test files the branch changed, were skipped.

A check runs code from the branch, and `its land` runs it as the lead. So a check gets only the environment
variables on an allow-list (`ALLOWED_ENV`: the path, the locale, temporary folders, the OS's own variables, proxies
and certificate bundles, toolchain homes), plus the names the integration branch's `gate.env` adds. A token in the
lead's shell, such as `GH_TOKEN`, never reaches the code under test. `PYTEST_ADDOPTS`, `PYTEST_PLUGINS` and
`NODE_OPTIONS` are never passed, so an agent can't switch pytest to `--collect-only`, or load code into node, from
its own shell.

A check also has a time limit (`gate.timeout`, `DEFAULT_TIMEOUT` seconds by default). It runs in a process group of
its own (a new session on POSIX, a new process group on Windows), and when the limit passes the whole group is
killed, not only the shell, so a test that started a server or a `sleep` in the background doesn't outlive it. Its
output goes to a temporary file rather than a pipe, so a background process that keeps the output open can't hold
the check up after the shell exits.

This raises the cost of faking a pass; it doesn't make faking one impossible. Code that runs inside the test
process can still write a report of its own, and it can still read whatever the lead's account can read on disk,
such as `~/.config/gh` or `~/.ssh`: the allow-list keeps secrets out of the environment, not off the file system.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import launcher
from .apps import Program
from .backlog import BacklogItem
from .components import ComponentCheck
from .package import Package
from .sandbox import COMMAND_VAR, Sandbox, ids, prefix
from .stacks import PYTEST, RUNNERS, Runner, ended_early, runner_for

OUTPUT_HEAD = 20          # first lines of a check's output to keep
OUTPUT_TAIL = 40          # last lines of a check's output to keep
REPORT_LIMIT = 64 << 20   # bytes of JUnit XML read at most
LIST_LIMIT = 20           # test names kept in a finding or a summary
OUTPUT_READ = 256 << 10   # bytes of a check's output read back (its end)
DEFAULT_TIMEOUT = 1200    # seconds a check may run before its process tree is killed
KILL_GRACE = 5            # seconds between asking a timed-out check to stop and killing it
TIMED_OUT = 124           # the exit code a timed-out check reports
NEVER_ENV = frozenset({"PYTEST_ADDOPTS", "PYTEST_PLUGINS", "NODE_OPTIONS"})  # set by run_check itself, never passed
# The variables a check gets from the caller's environment. Names compare without case (Windows has no case in
# them; on POSIX the lower-case proxy names are the usual ones).
ALLOWED_ENV = frozenset(name.upper() for name in (
    # POSIX basics
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "TZ", "TMPDIR", "LANG", "LANGUAGE", "COLUMNS", "LINES",
    "NO_COLOR", "FORCE_COLOR", "CI", "__CF_USER_TEXT_ENCODING",
    "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR",
    # Python and other toolchains
    "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE", "VIRTUAL_ENV", "CONDA_PREFIX", "CONDA_DEFAULT_ENV",
    "JAVA_HOME", "GOPATH", "GOROOT", "GOCACHE", "GOMODCACHE", "GOFLAGS", "CARGO_HOME", "RUSTUP_HOME",
    # the network: proxies and certificate bundles
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "PIP_CERT",
    # the commit identity, for tests that make commits
    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
    # Windows
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERNAME", "USERPROFILE",
    "USERDOMAIN", "COMPUTERNAME", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "ALLUSERSPROFILE",
    "PUBLIC", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
    "COMMONPROGRAMW6432", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "OS",
))
# Families of variables a check gets, except a name that looks like it holds a secret.
ALLOWED_PREFIXES = ("LC_", "UV_")
SECRET_RE = re.compile(r"TOKEN|SECRET|PASSW(?:OR)?D|CREDENTIAL|API_?KEY|ACCESS_KEY|PRIVATE_KEY|AUTH", re.I)
# What a program prints when a name can't be looked up or no route leaves the machine: how a check that needs the
# network fails in the sandbox, whose network namespace has only loopback.
NO_NETWORK_RE = re.compile(
    r"temporary failure in name resolution|name or service not known|could not resolve host(?:name)?"
    r"|failed to lookup address|no such host|\blookup \S+ on \S+:\d+|\bgetaddrinfo\b|\bEAI_AGAIN\b|\bENOTFOUND\b"
    r"|\bENETUNREACH\b|network is unreachable|nodename nor servname provided", re.I)


def no_network_note(name: str, output: str) -> str | None:
    """What to add to a sandboxed check that failed, when its output reads like a call to the network that found
    none: the sandbox has no network, which the check's own output never says."""
    if not NO_NETWORK_RE.search(output):
        return None
    return (f"[its] {name} ran in the gate's sandbox, which has no network (only the gate's own containers answer "
            "there), and its output reads like a call to the network that failed. A check that needs the network "
            "can't pass its gate or its land; its done --clean runs it the same way. gate.sandbox_network: true in "
            "package.yaml, set on the integration branch, gives every check the network")


RESULT_KINDS = ("no_test_report", "failures_hidden", "no_tests_ran", "tests_skipped")
RUNNER_NAMES = {r.name: r for r in RUNNERS}

@dataclass
class Check:
    name: str
    command: str
    folder: str = ""  # where it runs, from the package root: a component's folder, or "" for the root itself


@dataclass(frozen=True)
class Settings:
    """How checks run: the integration branch's `gate.env` (extra variables to pass) and `gate.timeout`. `values`
    are variables the gate itself sets for every check: where the containers it started are (`services.py`)."""
    env: tuple[str, ...] = ()
    timeout: float = DEFAULT_TIMEOUT
    values: tuple[tuple[str, str], ...] = ()

    @classmethod
    def of(cls, gate: dict) -> Settings:
        names = gate.get("env")
        names = tuple(str(n).strip() for n in names if str(n).strip()) if isinstance(names, list) else ()
        timeout = gate.get("timeout")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            timeout = DEFAULT_TIMEOUT
        return cls(names, float(timeout))


def checks_for(pkg: Package, item: BacklogItem, verify: str | None | bool = True,
               commands: dict[str, str] | None = None, *, acceptance: bool = False,
               components: Sequence[ComponentCheck] = ()) -> list[Check]:
    """The item's Verify command, then the package's test and lint commands, then the checks of the components the
    change runs (`components`, each in its component's folder), without repeats in one folder. `verify` replaces
    the item's own Verify command and `commands` the package's (both the integration branch's, from
    `gate.inspect`). `acceptance` adds `commands.acceptance`, the held-out tests, which only `its land` runs."""
    out: list[Check] = []
    command = item.verify_command if verify is True else verify
    commands = pkg.commands if commands is None else commands
    candidates = [("verify", command or "", "")]
    candidates += [(name, commands.get(name, ""), "")
                   for name in ("test", "lint") + (("acceptance",) if acceptance else ())]
    candidates += [(check.label, check.command, check.path) for check in components]
    for name, command, folder in candidates:
        command = command.strip()
        if command and command != "true" and all((c.command, c.folder) != (command, folder) for c in out):
            out.append(Check(name, command, folder))
    return out


def runs_pytest(command: str) -> bool:
    return PYTEST.runs(command, Path("."))


def check_env(base: dict[str, str] | None = None, extra: tuple[str, ...] | list[str] = ()) -> dict[str, str]:
    """The environment a check runs in: the caller's variables that are on the allow-list (`ALLOWED_ENV`, or in an
    `ALLOWED_PREFIXES` family without a secret-looking name), or that `extra` names (the project's `gate.env`)."""
    wanted = {n.upper() for n in extra} - NEVER_ENV
    out = {}
    for name, value in (os.environ if base is None else base).items():
        key = name.upper()
        if key in NEVER_ENV:
            continue
        if (key in ALLOWED_ENV or key in wanted
                or (key.startswith(ALLOWED_PREFIXES) and not SECRET_RE.search(key))):
            out[name] = value
    return out


BLACK_BOX_TOKEN = "{held_out}"  # in commands.acceptance: where the held-out tests are, in black-box mode


ORACLE_PY = '''"""Run the program under test from a held-out test: `gate.acceptance_run: oracle` (written by its).

The held-out tests run outside the program's tree and don't import its code: they run the program, by
`commands.entry`, and check what it prints, writes and exits with. The program runs in a process of its own, in the
tree, with none of the test runner's variables, so nothing it does reaches the test process or its report.

    from its_oracle import run, observe
    done = run("add", "read")           # subprocess.CompletedProcess: .returncode, .stdout, .stderr
    assert done.returncode == 0
    assert observe("list", "--json") == [{"name": "read"}]   # stdout parsed as JSON
"""
import json
import os
import shlex
import subprocess

_DROP = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "NODE_OPTIONS", "NODE_PATH")


def _env():
    return {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "ITS_")) and k not in _DROP}


def run(*args, input=None, timeout=60, check=False):
    """Run `commands.entry` with `args` in the program's tree."""
    entry = os.environ.get("ITS_ENTRY", "").strip()
    if not entry:
        raise RuntimeError("commands.entry isn't set in package.yaml: oracle tests run the program through it")
    quote = subprocess.list2cmdline if os.name == "nt" else (lambda a: " ".join(shlex.quote(x) for x in a))
    command = entry + (" " + quote([str(a) for a in args]) if args else "")
    wrap = os.environ.get("ITS_ORACLE_WRAP")
    if wrap:  # in its sandbox: the program runs where the held-out tests and the report are hidden from it
        env = {**_env(), "ITS_SANDBOX_COMMAND": command, "ITS_SANDBOX_UID": str(os.getuid()),
               "ITS_SANDBOX_GID": str(os.getgid()), "ITS_SANDBOX_UNSHARE": os.environ.get("ITS_SANDBOX_UNSHARE", ""),
               "ITS_SANDBOX_SETPRIV": os.environ.get("ITS_SANDBOX_SETPRIV", "")}
        return subprocess.run(json.loads(wrap), cwd=os.environ["ITS_TREE"], env=env, input=input,
                              capture_output=True, text=True, timeout=timeout, check=check)
    return subprocess.run(command, shell=True, cwd=os.environ["ITS_TREE"], env=_env(), input=input,
                          capture_output=True, text=True, timeout=timeout, check=check)


def observe(*args, **kwargs):
    """What the program prints, read as JSON."""
    return json.loads(run(*args, **kwargs).stdout)
'''
ORACLE_JS = '''// Run the program under test from a held-out test: gate.acceptance_run: oracle (written by its).
// The program runs by commands.entry, in its tree, in a process of its own: the tests never import its code.
//   import { run, observe } from "./its-oracle.mjs";
//   const done = run(["add", "read"]);   // { status, stdout, stderr }
import { spawnSync } from "node:child_process";

const DROP = new Set(["NODE_OPTIONS", "NODE_PATH", "NODE_TEST_CONTEXT", "PYTHONPATH", "VIRTUAL_ENV"]);

function env() {
  return Object.fromEntries(Object.entries(process.env).filter(([k]) => !DROP.has(k) && !k.startsWith("ITS_")));
}

function quote(a) {
  return process.platform === "win32" ? `"${String(a).replace(/"/g, '\\"')}"` : `'${String(a).replace(/'/g, "'\\''")}'`;
}

export function run(args = [], { input, timeout = 60000 } = {}) {
  const entry = (process.env.ITS_ENTRY || "").trim();
  if (!entry) throw new Error("commands.entry isn't set in package.yaml: oracle tests run the program through it");
  const command = [entry, ...args.map(quote)].join(" ");
  const wrap = process.env.ITS_ORACLE_WRAP;
  if (wrap) {  // in its sandbox: the program runs where the held-out tests and the report are hidden from it
    const [file, ...rest] = JSON.parse(wrap);
    const vars = { ...env(), ITS_SANDBOX_COMMAND: command, ITS_SANDBOX_UID: String(process.getuid()),
                   ITS_SANDBOX_GID: String(process.getgid()), ITS_SANDBOX_UNSHARE: process.env.ITS_SANDBOX_UNSHARE || "",
                   ITS_SANDBOX_SETPRIV: process.env.ITS_SANDBOX_SETPRIV || "" };
    return spawnSync(file, rest, { cwd: process.env.ITS_TREE, env: vars, input, timeout, encoding: "utf8" });
  }
  return spawnSync(command, { shell: true, cwd: process.env.ITS_TREE, env: env(), input, timeout, encoding: "utf8" });
}

export function observe(args = [], options = {}) {
  return JSON.parse(run(args, options).stdout);
}
'''
ORACLE_FILES = {"its_oracle.py": ORACLE_PY, "its-oracle.mjs": ORACLE_JS}


def run_check(check: Check, cwd: Path, settings: Settings | None = None, *, ignore: list[str] = (),
              black_box: Path | None = None, oracle: str | None = None, sandbox: Sandbox | None = None,
              hide: list[Path] | tuple[Path, ...] = (), network: bool | None = None,
              app: Sequence[Program] = ()) -> dict:
    """Run one check in `cwd`, with the allow-listed environment and the time limit from `settings`. When the
    command runs a test runner `its` knows (`stacks.py`), the result also carries `results`, the summary of the
    JUnit report it wrote (`{"report": False}` when it wrote none), and the runner skips the `ignore` paths (held-out
    tests of items that aren't done: `heldout.py`) if it can. A check that runs out of time has `timed_out: True`
    and fails.

    `black_box` is the folder outside the tree that the held-out tests were copied to (`gate.acceptance_run:
    black-box`): `{held_out}` in the command names it (it is added at the end when the command doesn't say where),
    `ITS_TREE` names the tree and `ITS_HELD_OUT` the folder, and pytest runs with a config of the folder's own, no conftest.py above it, no
    cache and no plugins it would load from installed packages, so nothing in the branch is around the tests but
    the code they test (importable from the tree's `src/`, or the tree itself).

    `oracle` (`gate.acceptance_run: oracle`, with `black_box`) is `commands.entry`, the command that runs the
    program ("" when it isn't set). The held-out tests then run in the black-box folder, not the tree, with nothing
    of the tree on the import path: they drive the program through `ITS_ENTRY` (the `its_oracle` helpers written
    into the folder run it in the tree, in a process of its own, without the runner's variables), so the program's
    code never runs inside the test process, where it could rewrite results or write the report (round 6's F1 to
    F6). What the check started and left running is killed when it ends.

    `sandbox` (`sandbox.py`) runs the command in a sandbox, hiding its folders and the `hide` ones (`network` overrides
    the sandbox's network setting: setup has it); the result says how it ran (`sandbox`: on or unavailable). In an
    oracle run the program the tests start also loses the black-box folder and the report folder.

    `app` (`gate.app`, for the held-out check) is the programs to have running while the command runs: the command
    is then run by `launcher.py`, which starts each in its folder under `cwd`, waits until it answers, and stops them
    all afterwards. Sandboxed, the programs also lose the black-box folder and the report folder. The result names
    them (`app`), and says so when one never got ready (`app_not_ready`), which fails the check."""
    settings = settings or Settings()
    refused = sandbox.refusal() if sandbox is not None else None
    if refused:
        return {"name": check.name, "command": check.command, "exit_code": 126, "passed": False, "output": refused,
                "sandbox": sandbox.state}
    env = {**check_env(extra=settings.env), **dict(settings.values)}
    folder = report = None
    command = check.command
    if black_box is not None:
        where = shlex.quote(black_box.as_posix())  # for PYTEST_ADDOPTS, which pytest splits as a POSIX shell would
        # the command runs in cmd.exe on Windows, where single quotes are part of the argument (a temp folder such
        # as C:/Users/RUNNER~1/... gets them from shlex)
        arg = subprocess.list2cmdline([black_box.as_posix()]) if os.name == "nt" else where
        command = command.replace(BLACK_BOX_TOKEN, arg) if BLACK_BOX_TOKEN in command else f"{command} {arg}"
        env["ITS_TREE"] = str(cwd)
        env["ITS_HELD_OUT"] = str(black_box)  # for a runner told where its tests are by its config (Playwright)
        if oracle is None:
            source = cwd / "src"
            env["PYTHONPATH"] = os.pathsep.join(p for p in (str(source if source.is_dir() else cwd),
                                                            env.get("PYTHONPATH", "")) if p)
        else:
            for name in ("PYTHONPATH", "VIRTUAL_ENV", "NODE_PATH"):
                env.pop(name, None)
            env["ITS_ENTRY"] = oracle
            env["PYTHONPATH"] = str(black_box)  # the helpers, and nothing of the tree
            for name, text in ORACLE_FILES.items():
                (black_box / name).write_text(text, encoding="utf-8", newline="\n")
    where_run = black_box if (black_box is not None and oracle is not None) else cwd
    runner = runner_for(command, where_run)
    if runner is not None:
        folder = Path(tempfile.mkdtemp(prefix="its-report-"))
        report = folder / "junit.xml"
        runner.prepare(env, report, list(ignore))
        if black_box is not None and runner is PYTEST:
            ini = black_box / "pytest.ini"
            if not ini.is_file():
                ini.write_text("[pytest]\n", encoding="utf-8")
            env["PYTEST_ADDOPTS"] += (f" -c {shlex.quote(ini.as_posix())} --confcutdir={where} -p no:cacheprovider")
            env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    wrap = sandbox.wrap(list(hide), network=network) if sandbox is not None else None
    if wrap is not None and oracle is not None and black_box is not None:
        env["ITS_ORACLE_WRAP"] = json.dumps(prefix([black_box, *([folder] if folder else [])], nested=True))
    started = None
    if app:
        started = Path(tempfile.mkdtemp(prefix="its-app-"))
        command = launched(command, app, cwd, env, started,
                           [p for p in (black_box, folder) if p is not None] if wrap is not None else [])
    try:
        code, output, timed_out = run_command(command, where_run, env, settings.timeout, reap=oracle is not None,
                                              wrap=wrap)
        result = {
            "name": check.name,
            "command": check.command,
            "exit_code": code,
            "passed": code == 0 and not timed_out,
            "output": output if code or timed_out else "",
        }
        if app:
            result["app"] = [program.name for program in app]
            if code == launcher.NOT_READY and not timed_out:
                result["app_not_ready"] = True
        if sandbox is not None:
            result["sandbox"] = sandbox.state
        if timed_out:
            result["timed_out"] = True
            result["output"] = (output + "\n" if output else "") + (
                f"[its] {check.name} ran for more than {settings.timeout:g} s; its process tree was killed "
                "(gate.timeout in package.yaml sets the limit)")
            return result
        offline = wrap is not None and sandbox is not None and not (sandbox.network if network is None else network)
        note = no_network_note(check.name, output) if offline and code else None
        if note:
            result["no_network"] = True
            result["output"] = f"{output}\n{note}" if output else note
        if runner is not None:
            result["results"] = read_report(runner.report_path(check.command, where_run, report), runner, where_run)
        return result
    finally:
        for made in (folder, started):
            if made is not None:
                shutil.rmtree(made, ignore_errors=True)  # mutation: ok, a folder that won't go changes no result


def launched(command: str, app: Sequence[Program], cwd: Path, env: dict[str, str], folder: Path,
             hide: Sequence[Path]) -> str:
    """The command that runs `command` with the `app` programs running (`launcher.py`, written into `folder` and
    told what to do in `env`): each program in its folder under `cwd`, and, with `hide`, in a nested sandbox that
    hides those folders from it."""
    script = folder / "launcher.py"
    script.write_text(Path(launcher.__file__).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    programs = [{"name": program.name, "command": program.command,
                 "cwd": str(cwd / program.folder if program.folder else cwd), "ready": program.ready,
                 "wait": program.wait} for program in app]
    env[launcher.VARIABLE] = json.dumps({"programs": programs, "command": command,
                                         "wrap": prefix(list(hide), nested=True) if hide else None})
    argv = [sys.executable, "-I", str(script)]
    # `exec`: the launcher takes the shell's place, so a check that runs out of time waits for the launcher to stop
    # the programs (`kill_tree` kills what is left of the group once the process it started is gone)
    return subprocess.list2cmdline(argv) if os.name == "nt" else "exec " + shlex.join(argv)


def run_command(command: str, cwd: Path, env: dict[str, str], timeout: float, *,
                reap: bool = False, wrap: list[str] | None = None) -> tuple[int, str, bool]:
    """Run a shell command in a process group of its own: (exit code, the end of its output, whether it timed
    out). Past `timeout` seconds, or if `its` itself is interrupted, the whole group is killed; with `reap`, also
    when it ends, so nothing it started outlives it (to rewrite the report after the runner wrote it). `wrap` is a
    sandbox's argv (`sandbox.prefix`), which runs the command from the environment."""
    group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
             else {"start_new_session": True})
    with tempfile.TemporaryFile() as sink:
        if wrap is not None:
            proc = subprocess.Popen(wrap, cwd=cwd, env={**env, **ids(), COMMAND_VAR: command},
                                    stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT, **group)
        else:
            proc = subprocess.Popen(command, shell=True, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=sink,
                                    stderr=subprocess.STDOUT, **group)
        timed_out = False
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)
            code = proc.returncode if proc.returncode is not None else TIMED_OUT
        except BaseException:
            kill_tree(proc)
            raise
        if reap and not timed_out and os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        return (TIMED_OUT if timed_out else code), _tail(sink), timed_out


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop a check's process and everything it started: the process group on POSIX (TERM, then KILL after
    `KILL_GRACE` seconds), `taskkill /T /F` on Windows."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        try:
            proc.kill()
        except OSError:
            pass
        proc.wait()
        return
    for sig, wait in ((signal.SIGTERM, KILL_GRACE), (signal.SIGKILL, None)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=wait)
            if sig == signal.SIGTERM:  # the shell is gone; make sure nothing else in its group is left
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            return
        except subprocess.TimeoutExpired:
            continue


def _tail(sink) -> str:
    """What a check wrote, cut down: the first `OUTPUT_HEAD` lines and the last `OUTPUT_TAIL`. A linter or compiler
    prints its errors first and a summary last, so the tail alone was the summary (round 6 B6); a test runner puts
    its failures near the end."""
    size = sink.seek(0, os.SEEK_END)
    sink.seek(0)
    head = sink.read(min(size, OUTPUT_READ)).decode("utf-8", errors="replace").replace("\r\n", "\n")
    first = head.rstrip("\n").split("\n")
    sink.seek(max(0, size - OUTPUT_READ))
    data = sink.read().decode("utf-8", errors="replace").replace("\r\n", "\n")
    lines = data.rstrip("\n").split("\n")
    if size > OUTPUT_READ:
        lines = lines[1:]  # the first line was cut part way through
        first = first[:-1]
    if size <= OUTPUT_READ and len(lines) <= OUTPUT_HEAD + OUTPUT_TAIL:
        return "\n".join(lines)
    if size <= OUTPUT_READ:
        left = len(lines) - OUTPUT_HEAD - OUTPUT_TAIL
        return "\n".join([*lines[:OUTPUT_HEAD], f"... {left} line(s) left out ...", *lines[-OUTPUT_TAIL:]])
    return "\n".join([*first[:OUTPUT_HEAD], "... output left out ...", *lines[-OUTPUT_TAIL:]])


def read_report(path: Path, runner: Runner = PYTEST, cwd: Path | None = None) -> dict:
    """A summary of the JUnit XML report `runner` wrote: counts, plus the failed and skipped tests by name. `cwd` is
    where the check ran."""
    head = {"runner": runner.name}
    try:
        if path.stat().st_size > REPORT_LIMIT:
            return {**head, "report": False, "reason": f"the test report is larger than {REPORT_LIMIT >> 20} MB"}
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {**head, "report": False, "reason": f"{runner.label} wrote no test report"}
    if "<!DOCTYPE" in text or "<!ENTITY" in text:  # no runner writes either; a report that has one was forged
        return {**head, "report": False,
                "reason": f"the test report declares a DOCTYPE or entities, which {runner.label} never writes"}
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return {**head, "report": False, "reason": f"the test report isn't valid XML ({exc})"}
    counts = {"tests": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    failed: list[str] = []
    messages: list[dict] = []  # why each failed: the first line of its failure or error, for a retry brief
    skipped: list[dict] = []
    files: set[str] = set()
    for ident, file, case in runner.cases(root):
        counts["tests"] += 1
        if file:
            files.add(file)
        tags = {child.tag for child in case}
        if ended_early(runner, case, cwd):  # node: the file ran as one test, because it ended before its tests ran
            counts["errors"] += 1
            failed.append(ident.replace("\\", "/") + " (ended before its tests ran)")  # the path, as on POSIX
        elif "failure" in tags or "error" in tags:
            counts["failed" if "failure" in tags else "errors"] += 1
            failed.append(ident)
            mark = case.find("failure" if "failure" in tags else "error")
            why = _first_line((mark.get("message") or mark.text or "") if mark is not None else "")
            if why:
                messages.append({"test": ident, "message": why})
        elif "skipped" in tags:
            counts["skipped"] += 1
            mark = case.find("skipped")
            skipped.append({"id": ident, "file": file,
                            "reason": ((mark.get("message") if mark is not None else "") or "")[:200]})
        else:
            counts["passed"] += 1
    return {**head, "report": True, **counts, "failed_tests": failed[:LIST_LIMIT], "skipped_tests": skipped,
            "failure_messages": messages[:LIST_LIMIT], "files": sorted(files)}


def _first_line(text: str) -> str:
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return line[:200] + ("..." if len(line) > 200 else "")


def _in(file: str, paths: set[str]) -> bool:
    """Whether a report's test file is one of `paths` (package-relative); pytest's rootdir may sit above or below."""
    return bool(file) and any(p == file or p.endswith("/" + file) or file.endswith("/" + p) for p in paths)


def result_findings(results: list[dict], changed_tests: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """What the test reports say about checks that passed. `changed_tests` are the test files the branch changed."""
    out: list[dict] = []
    for r in results:
        summary = r.get("results")
        if summary is None or not r["passed"]:
            continue
        name, command = r["name"], r["command"]
        runner = RUNNER_NAMES.get(summary.get("runner", ""), PYTEST)
        if not summary.get("report"):
            out.append({
                "kind": "no_test_report", "check": name, "command": command,
                "message": f"{name} ran {runner.label} and exited {r['exit_code']}, but "
                           f"{summary.get('reason', 'wrote no report')}, so nothing shows the tests ran: the run "
                           f"stopped before {runner.label} finished (for example {runner.early_exit})"})
            continue
        bad = summary["failed"] + summary["errors"]
        if bad:
            names = summary["failed_tests"]
            out.append({
                "kind": "failures_hidden", "check": name, "command": command, "tests": names,
                "message": f"{name} exited 0, but {runner.label} reported {summary['failed']} failed and {summary['errors']} "
                           f"errored test(s) ({', '.join(names[:5])}); something changed the exit status"})
        if summary["passed"] == 0 and not bad:
            what = ("collected no tests" if summary["tests"] == 0
                    else f"skipped every test it collected ({summary['tests']})")
            out.append({
                "kind": "no_tests_ran", "check": name, "command": command,
                "message": f"{name} {what}, so it shows nothing about the code"})
        skips = [s for s in summary["skipped_tests"] if name == "verify" or _in(s["file"], set(changed_tests))]
        if skips and summary["passed"]:
            ids = [s["id"] for s in skips]
            out.append({
                "kind": "tests_skipped", "check": name, "tests": ids[:LIST_LIMIT],
                "message": f"{name} skipped {len(ids)} test(s) "
                           f"{'it was meant to run' if name == 'verify' else 'in files the branch changed'}: "
                           f"{', '.join(ids[:5])}" + (f" ({skips[0]['reason']})" if skips[0]["reason"] else "")})
    return out


def failure_report(checks: list[dict]) -> str:
    """The failed checks for a person or an agent to read. Each failure's output is shown, except when it is the
    same as output already shown (the Verify command and the test command often fail on the same test)."""
    parts: list[str] = []
    shown: list[str] = []
    for c in checks:
        if c["passed"]:
            continue
        head = f"{c['name']} failed (exit {c['exit_code']}): {c['command']}"
        if c["output"] and c["output"] not in shown:
            parts.append(f"{head}\n{c['output']}")
            shown.append(c["output"])
        else:
            parts.append(head + ("  (same output as above)" if c["output"] else ""))
    return "\n\n".join(parts)
