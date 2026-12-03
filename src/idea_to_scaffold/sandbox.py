"""The sandbox a check runs in (phase 21): what the scratch tree (`judge.py`) can't keep from a check.

On Linux, with `unshare` and `setpriv` (util-linux) and unprivileged user namespaces, each check of land, gate and
`done --clean` runs as:

- its own process space (a PID namespace, with its own /proc): it sees no other process, the lead's `its` and its
  variables included, and when the check's shell ends the kernel kills everything left in the namespace, so
  nothing it started (`setsid`, a double fork) outlives it to rewrite a report or the tree;
- no network (a network namespace with only loopback), unless `gate.sandbox_network: true`; setup keeps the network,
  for installing dependencies. The one exception is the containers the gate started (`gate.services`): the ports
  they publish answer on loopback in the sandbox too (`relay.py`), and nothing else does;
- the lead's folders hidden (an empty, unreadable folder mounted over each): the state folder with the held-out
  store, the lead's repository and its git folder, and, for every check but the held-out one, the folder the
  held-out tests were copied to;
- no privileges: the command runs as an ordinary user (the lead's own user ID, or 1000 for root) in a user namespace
  nested in the one that made the mounts, with `no_new_privs`, so it can't unmount what hides a folder, override a
  file's permissions, or gain root through sudo or a setuid binary. It still owns the tree's files, so it can make a
  read-only one writable again: what catches a rewrite is the comparison after each check (`tree_changed_by_check`).

In an oracle run (`gate.acceptance_run: oracle`) the program the held-out tests start runs in a nested namespace that
also hides the held-out tests and the report folder, so the code under test can't read the tests, print them to a
log, or touch the report the test runner writes (`its_oracle.run` reads the argv for it from `ITS_ORACLE_WRAP`).

`gate.sandbox`: `auto` (the default) uses it where it works and runs the check without it elsewhere (macOS, Windows,
a kernel that refuses user namespaces), saying so in the result (`sandbox: unavailable`); `require` fails the check
instead, and so does `ITS_SANDBOX=require` in the environment (the scaffolded `its-gate.yml` sets it); `off` never
uses it. What it doesn't do: keep a check from reading files the lead's user can read outside the hidden folders, or
keep code that runs inside the test process (the agent's own tests, or held-out tests run in-tree or black-box) from
rewriting that process's results: only oracle runs keep the program out of the process that judges it.
"""
from __future__ import annotations

import functools
import os
import shutil
import subprocess
import sys
from pathlib import Path

MODES = ("auto", "require", "off")
COMMAND_VAR = "ITS_SANDBOX_COMMAND"
# Bring loopback up in the new network namespace without iproute2 (a slim image has no `ip`): SIOCGIFFLAGS, then
# SIOCSIFFLAGS with IFF_UP. Run by the interpreter `its` runs on, as the namespace's root.
LOOPBACK = ("import fcntl, socket, struct\n"
            "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
            "flags = struct.unpack('16sH22x', fcntl.ioctl(s, 0x8913, struct.pack('16sH22x', b'lo', 0)))[1]\n"
            "fcntl.ioctl(s, 0x8914, struct.pack('16sH22x', b'lo', flags | 1))\n")

# Run as the namespace's root, which can mount: hide each folder named (exit 125 when one can't be), bring loopback up,
# open the ports of the gate's containers there when the gate started any (`relay.py`; exit 125 when it can't), then
# run the check's command as an ordinary user in a user namespace of its own, with no_new_privs: no capability
# over the mounts (it can't unmount what hides a folder, or mount), none to override file permissions, and no way back
# to root through sudo or a setuid binary.
SCRIPT = r'''for d in "$@"; do
  if [ -d "$d" ]; then mount -t tmpfs -o size=16k,mode=000 its-hidden "$d" || exit 125
  elif [ -e "$d" ]; then mount --bind /dev/null "$d" || exit 125
  fi
done
"$ITS_SANDBOX_PYTHON" -I -c "$ITS_SANDBOX_LOOPBACK" 2>/dev/null || ip link set lo up 2>/dev/null
if [ -n "$ITS_SANDBOX_FORWARD" ]; then "$ITS_SANDBOX_PYTHON" -I -c "$ITS_SANDBOX_RELAY" || exit 125; fi
exec "$ITS_SANDBOX_UNSHARE" --user --map-user="$ITS_SANDBOX_UID" --map-group="$ITS_SANDBOX_GID" -- \
  "$ITS_SANDBOX_SETPRIV" --no-new-privs -- /bin/sh -c "$ITS_SANDBOX_COMMAND"
'''


def mode(configured: str) -> str:
    """The mode a check runs with: `gate.sandbox`, raised to `require` by ITS_SANDBOX=require (never lowered)."""
    if os.environ.get("ITS_SANDBOX", "").strip().lower() in ("require", "required"):
        return "require"
    return configured if configured in MODES else "auto"


def parse(value: object) -> str:
    """gate.sandbox as written: auto, require or off, in any case (YAML reads a bare `off` as false and `on` as
    true). A value that isn't one of them is `require`: a misspelt setting fails closed, where the sandbox doesn't
    work, rather than quietly running checks without it."""
    if value is None:
        return "auto"
    if value is False:
        return "off"
    text = str(value).strip().lower()
    return text if text in MODES else "require"


@functools.lru_cache(maxsize=1)
def _tools() -> tuple[str, str] | None:
    """util-linux's unshare and setpriv, found once (a check's PATH may not have them)."""
    if not sys.platform.startswith("linux"):
        return None
    unshare, setpriv = shutil.which("unshare"), shutil.which("setpriv")
    return (unshare, setpriv) if unshare and setpriv else None


@functools.cache
def _relay() -> str:
    """The text of `relay.py`: the sandbox runs it as a program, to open the ports of the gate's containers."""
    return Path(__file__).with_name("relay.py").read_text(encoding="utf-8")


def ids() -> dict[str, str]:
    """The variables the script reads: the user and group the command runs as (the lead's, or 1000 for root)."""
    tools = _tools()
    uid = os.getuid() if hasattr(os, "getuid") else 0
    gid = os.getgid() if hasattr(os, "getgid") else 0
    return {"ITS_SANDBOX_UID": str(uid or 1000), "ITS_SANDBOX_GID": str(gid or 1000),
            "ITS_SANDBOX_PYTHON": sys.executable, "ITS_SANDBOX_LOOPBACK": LOOPBACK, "ITS_SANDBOX_RELAY": _relay(),
            "ITS_SANDBOX_UNSHARE": tools[0] if tools else "unshare", "ITS_SANDBOX_SETPRIV": tools[1] if tools else "setpriv"}


def prefix(hide: list[Path] | tuple[Path, ...] = (), *, network: bool = False, nested: bool = False) -> list[str]:
    """The argv that runs `$ITS_SANDBOX_COMMAND` sandboxed, hiding the `hide` folders. `nested` (for the program an
    oracle test starts, already in the check's sandbox): only a mount namespace, so it also loses the folders."""
    tools = _tools()
    unshare = tools[0] if tools else "unshare"
    args = [unshare, "--user", "--map-root-user", "--mount"]
    if not nested:
        args += ["--pid", "--fork", "--kill-child", "--mount-proc"] + ([] if network else ["--net"])
    return [*args, "/bin/sh", "-c", SCRIPT, "its-sandbox", *[str(p) for p in hide]]


@functools.lru_cache(maxsize=1)
def available() -> bool:
    """Whether checks can run sandboxed here: Linux, util-linux's unshare and setpriv, and user namespaces the
    kernel lets this user make (Ubuntu 24.04 restricts them; `sysctl kernel.apparmor_restrict_unprivileged_userns=0`
    lifts that)."""
    if _tools() is None:
        return False
    try:
        proc = subprocess.run(prefix(), env={**os.environ, **ids(), COMMAND_VAR: "exit 0"}, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def hidden(paths: list[Path | None], keep: list[Path]) -> list[Path]:
    """The `paths` that exist, real, without repeats, leaving out any that holds or is a `keep` folder (the tree the
    check runs in: hiding it would hide the check's own files)."""
    out: list[Path] = []
    kept = [Path(os.path.realpath(k)) for k in keep]
    for path in paths:
        if path is None:
            continue
        real = Path(os.path.realpath(path))
        if not real.exists() or real in out or real == Path("/"):
            continue
        if any(k == real or real in k.parents for k in kept):
            continue
        out.append(real)
    return out


class Sandbox:
    """How a runner's checks are wrapped: `hide` for every check, `box` too for every check but the held-out one."""

    def __init__(self, how: str, hide: list[Path], *, network: bool = False):
        self.mode = mode(how)
        self.hide = hide
        self.network = network
        self.active = self.mode != "off" and available()

    @property
    def state(self) -> str:
        """What the result says: `on`, `off` (gate.sandbox: off) or `unavailable`."""
        return "on" if self.active else ("off" if self.mode == "off" else "unavailable")

    def refusal(self) -> str | None:
        """Why a check can't run, when the sandbox is required and doesn't work here."""
        if self.mode == "require" and not self.active:
            return ("[its] the sandbox is required (gate.sandbox: require, or ITS_SANDBOX=require) but doesn't work "
                    "here: checks run sandboxed on Linux with util-linux's unshare and setpriv and unprivileged user "
                    "namespaces (on Ubuntu 24.04: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0)")
        return None

    def wrap(self, extra: list[Path] = (), *, network: bool | None = None) -> list[str] | None:
        if not self.active:
            return None
        return prefix([*self.hide, *extra], network=self.network if network is None else network)


def for_lead(how: str, lead: Path, *, network: bool = False, also: list[Path | None] = (),
             keep: list[Path] = (), git: bool = False) -> Sandbox | None:
    """The sandbox for checks run for the repository at `lead` (`gate.sandbox` is `how`): hiding every state folder,
    the lead's repository and its git folder, and the `also` folders; never a `keep` folder or one that holds it.
    `git` leaves the git folder visible, for a check that runs in a worktree linked to it (red on parent, a
    reviewer's repro, `gate.check_tree: worktree`), whose git commands need it; the held-out store isn't in it. None
    when it is off."""
    if mode(how) == "off":
        return None
    from . import gitx
    from .locking import state_root
    common = gitx.run(lead, "rev-parse", "--path-format=absolute", "--git-common-dir")
    git_dir = Path(common.stdout.strip()) if common.returncode == 0 and common.stdout.strip() else None
    main = git_dir.parent if git_dir is not None and git_dir.name == ".git" else None
    return Sandbox(how, hidden([state_root(), lead, None if git else git_dir, main, *also], keep=list(keep)),
                   network=network)
