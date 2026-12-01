"""`its upgrade`: move this install of `its` to a release, with one command.

A release is a tag `vX.Y.Z`, with `aN`, `bN` or `rcN` after it for a pre-release, on the repository `its` is
installed from. `its upgrade` reads the tags there, picks the newest release, and runs the installer this `its`
came from (`uv tool`, `pipx` or `pip`) on that tag. An install of a pre-release follows pre-releases; an install of
a final release follows final releases unless `--pre` asks for more. `--to TAG` names the release instead, an older
one included. An editable install is a checkout: it is updated with git, so no command is run for it.

`make_plan` and what it calls are pure. `upgrade` carries a plan out; what it needs from the machine (the tags,
the record of the install, the installer) comes in as arguments, with the real ones as defaults.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Literal

from .contract import SCHEMA, WorkError

ITS_REPO = "https://github.com/rhagan9202/idea-to-scaffold"
DISTRIBUTION = "idea-to-scaffold"

Install = Literal["uv-tool", "pipx", "pip", "editable"]

_VERSION = re.compile(r"v?([0-9]+)\.([0-9]+)(?:\.([0-9]+))?(?:(a|b|rc)([0-9]+))?", re.ASCII)
_RANK = {"a": 0, "b": 1, "rc": 2, "": 3}  # mutation: ok, only the order of the ranks matters, not their values
_TAG_REF = "refs/tags/"


@dataclass(frozen=True)
class Version:
    """A release's version. `pre` is `a`, `b`, `rc` or empty for a final release."""
    major: int
    minor: int
    patch: int
    pre: str = ""
    pre_number: int = 0

    @property
    def key(self) -> tuple[int, int, int, int, int]:
        """Sorts as releases do: a pre-release before its final release, `a` before `b` before `rc`."""
        return (self.major, self.minor, self.patch, _RANK[self.pre], self.pre_number)

    @property
    def is_pre(self) -> bool:
        return self.pre != ""

    @property
    def number(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}" + (f"{self.pre}{self.pre_number}" if self.pre else "")

    @property
    def tag(self) -> str:
        return f"v{self.number}"


def parse_version(text: str) -> Version | None:
    """The release `text` names (`0.9.0b1`, `v0.9.0b1`, `1.2`), or None: a development or local version, or
    anything else, is not a release."""
    match = _VERSION.fullmatch(text)
    if match is None:
        return None
    major, minor, patch, pre, number = match.groups()
    return Version(int(major), int(minor), int(patch or 0), pre or "", int(number or 0))


def release_tags(ls_remote: str) -> list[Version]:
    """The releases in the output of `git ls-remote --tags`, oldest first. Only `refs/tags/v…` lines count; the
    peeled line of an annotated tag (`…^{}`) is the same release."""
    found: dict[tuple[int, int, int, int, int], Version] = {}
    for line in ls_remote.splitlines():
        _, _, ref = line.partition("\t")
        if not ref.startswith(_TAG_REF + "v"):
            continue
        version = parse_version(ref[len(_TAG_REF):].removesuffix("^{}"))
        if version is not None and ref.removesuffix("^{}") == _TAG_REF + version.tag:
            found[version.key] = version
    return [found[key] for key in sorted(found)]


def choose(current: Version | None, available: list[Version], *, pre: bool) -> Version | None:
    """The newest release to move to: pre-releases count only with `pre` or from a pre-release install."""
    with_pre = pre or (current is not None and current.is_pre)
    candidates = [v for v in available if with_pre or not v.is_pre]
    return max(candidates, key=lambda v: v.key, default=None)


def detect_install(direct_url: str | None, exists: Callable[[str], bool]) -> Install:
    """How this `its` was installed. `direct_url` is the text of the install's `direct_url.json` (None without
    one); `exists` says whether a file of that name sits at the top of the environment `its` runs in."""
    if direct_url:
        try:
            record = json.loads(direct_url)
        except ValueError:
            record = None
        info = record.get("dir_info") if isinstance(record, dict) else None
        if isinstance(info, dict) and info.get("editable") is True:
            return "editable"
    if exists("uv-receipt.toml"):
        return "uv-tool"
    if exists("pipx_metadata.json"):
        return "pipx"
    return "pip"


def install_command(install: Install, tag: str, python: str) -> list[str]:
    """The one command that installs the release `tag` over an install of kind `install`."""
    spec = f"git+{ITS_REPO}@{tag}"
    if install == "uv-tool":
        return ["uv", "tool", "install", "--force", spec]
    if install == "pipx":
        return ["pipx", "install", "--force", spec]
    if install == "pip":
        return [python, "-m", "pip", "install", "--upgrade", spec]
    raise ValueError("an editable install is a checkout: there is no install command for it")


@dataclass(frozen=True)
class Plan:
    current: str               # the installed version, as it reports itself
    latest: str                # the newest release this install follows
    target: str                # the release to move to: `latest`, or what `--to` named
    up_to_date: bool           # nothing to do
    install: Install
    command: list[str] | None  # what to run; None when up to date, or for an editable install

    def to_dict(self) -> dict[str, object]:
        return {"current": self.current, "latest": self.latest, "target": self.target,
                "up_to_date": self.up_to_date, "install": self.install, "command": self.command}


def make_plan(current: str, ls_remote: str, install: Install, *, to: str | None, pre: bool, python: str) -> Plan:
    """What `its upgrade` will do. Raises LookupError when there is no release to move to, or `to` isn't one."""
    available = release_tags(ls_remote)
    names = ", ".join(v.tag for v in available)
    if not available:
        raise LookupError(f"no release is tagged at {ITS_REPO} yet")
    installed = parse_version(current)
    latest = choose(installed, available, pre=pre)
    if latest is None:
        raise LookupError(f"only pre-releases are tagged ({names}): pass --pre to move to one")
    target = latest
    if to is not None:
        wanted = parse_version(to)
        if wanted is None or wanted not in available:
            raise LookupError(f"{to} isn't a release; the releases are {names}")
        target = wanted
        up_to_date = installed == target
    else:
        up_to_date = installed is not None and installed.key >= target.key
    command = None if up_to_date or install == "editable" else install_command(install, target.tag, python)
    return Plan(current, latest.tag, target.tag, up_to_date, install, command)


# --- the parts that touch the machine --------------------------------------------------------------------------

def installed_direct_url() -> str | None:
    """The `direct_url.json` of this install, or None."""
    try:
        return metadata.distribution(DISTRIBUTION).read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        return None


def environment_has(name: str) -> bool:
    """Whether the environment `its` runs in has the file `name` at its top (a `uv tool` or pipx marker)."""
    return (Path(sys.prefix) / name).is_file()


def remote_tags(repo: str = ITS_REPO, timeout: float = 30.0) -> str:
    """`git ls-remote --tags` for `repo`. Raises OSError when git can't be run or can't reach it."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        done = subprocess.run(["git", "ls-remote", "--tags", repo], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired as err:
        raise OSError(f"git ls-remote gave no answer in {timeout:g} s") from err
    if done.returncode != 0:
        raise OSError(done.stderr.strip() or f"git ls-remote exited {done.returncode}")
    return done.stdout


def run(command: list[str]) -> tuple[int, str]:
    """Run the install command. Returns its exit code and its output (127 when the installer isn't found)."""
    try:
        done = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return 127, f"{command[0]} isn't on PATH"
    return done.returncode, (done.stdout + done.stderr).strip()


def replaces_itself_while_running(platform: str = sys.platform) -> bool:
    """Whether an installer can replace the running `its`. Windows locks a running program's file, so there the
    command is shown for the person to run once `its` has exited."""
    return not platform.startswith("win")


def command_text(command: list[str], platform: str = sys.platform) -> str:
    """`command` as one line to paste into a shell."""
    return subprocess.list2cmdline(command) if platform.startswith("win") else shlex.join(command)


def upgrade(current: str, *, check: bool, to: str | None, pre: bool,
            tags: Callable[[], str] = remote_tags,
            direct_url: Callable[[], str | None] = installed_direct_url,
            exists: Callable[[str], bool] = environment_has,
            runner: Callable[[list[str]], tuple[int, str]] = run,
            can_replace: Callable[[], bool] = replaces_itself_while_running,
            python: str = sys.executable) -> dict[str, object]:
    """`its upgrade`: the plan as a payload, carried out unless `check`. `upgraded` says whether the installer
    ran and succeeded; `manual` that the command is left for the person to run. Raises WorkError when the releases
    can't be read, there is none to move to, the install is a checkout, or the installer fails."""
    try:
        listing = tags()
    except OSError as err:
        raise WorkError("upgrade_unreachable", f"the releases at {ITS_REPO} couldn't be read: {err}") from err
    try:
        plan = make_plan(current, listing, detect_install(direct_url(), exists), to=to, pre=pre, python=python)
    except LookupError as err:
        raise WorkError("no_release", str(err)) from err
    payload: dict[str, object] = {"schema": SCHEMA, "ok": True, **plan.to_dict(), "upgraded": False, "manual": False}
    if check or plan.up_to_date:
        return payload
    if plan.command is None:
        raise WorkError("editable_install", "this its runs from a checkout (an editable install), so it is updated "
                        f"with git: git fetch --tags && git checkout {plan.target}", details={"target": plan.target})
    if not can_replace():
        return {**payload, "manual": True}
    code, output = runner(plan.command)
    if code != 0:
        raise WorkError("upgrade_failed", f"{command_text(plan.command)} exited {code}",
                        details={"command": plan.command, "output": output})
    return {**payload, "upgraded": True}
