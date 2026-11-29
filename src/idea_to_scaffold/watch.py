"""`its status --watch`: the inbox, kept current, for a terminal pane, a status line or a dashboard.

Every `interval` seconds it takes a cheap fingerprint of what `its status` reads: every ref's commit (one
`for-each-ref`), the current branch, the backlog, package.yaml and proposals in the working tree, and the state
folder (claims, reviews, the run ledger). Only when that changes does it read the status again and show it, and at
least once a minute anyway, since a claim goes stale with time alone. With `--fetch` it fetches first, and again
when a minute has passed since the last fetch.

`--notify CMD` runs CMD (through the shell) each time a claim enters `needs_you` or `ready_to_land`, after the first
reading: what is already there when the watch starts is on screen. The command gets `ITS_ID`, `ITS_ATTENTION`,
`ITS_STATE` and `ITS_MESSAGE` in its environment, for example `--notify 'notify-send its "$ITS_MESSAGE"'`."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from . import claims as cl
from . import gitx, locking
from .backlog import BACKLOG
from .package import Package

REFRESH = 60.0          # read the status at least this often (seconds), changed or not
FETCH_EVERY = 60.0      # with --fetch, fetch at most this often
NOTIFY_TIMEOUT = 30.0
NOTIFIED = ("needs_you", "ready_to_land")


def fingerprint(pkg: Package) -> str:
    """A digest of what `its status` reads that can change while it runs."""
    digest = hashlib.sha1()
    if cl.in_git(pkg.root):
        digest.update(gitx.run(pkg.root, "for-each-ref", "--format=%(refname) %(objectname)").stdout.encode())
        digest.update(gitx.run(pkg.root, "symbolic-ref", "-q", "HEAD").stdout.encode())
        store = locking.state_dir(pkg.root)
        if store is not None and store.is_dir():
            for path in sorted(store.rglob("*")):
                if path.is_file() and not path.name.endswith((".tmp", ".lock", "-cache.json")):
                    _stamp(digest, path)
    for path in (pkg.path_of(BACKLOG), pkg.manifest_path):
        _stamp(digest, path)
    if pkg.proposals_dir.is_dir():
        for path in sorted(pkg.proposals_dir.iterdir()):
            _stamp(digest, path)
    return digest.hexdigest()


def _stamp(digest, path: Path) -> None:
    try:
        info = path.stat()
    except OSError:
        digest.update(f"{path}\0-\n".encode())
        return
    digest.update(f"{path}\0{info.st_size}\0{info.st_mtime_ns}\n".encode())


def entered(before: dict[str, str] | None, claims: list[dict]) -> list[dict]:
    """The claims that moved into a group `--notify` reports since the last reading (none on the first)."""
    if before is None:
        return []
    return [c for c in claims if c.get("attention") in NOTIFIED and before.get(c["id"]) != c["attention"]]


def message(claim: dict) -> str:
    group = claim["attention"].replace("_", " ")
    why = claim.get("blocked_reason") if claim["state"] == "blocked" else None
    state = claim["state"].replace("_", " ")
    return f"{claim['id']} {group}" + (f": {state}" if state != group else "") + (f" ({why})" if why else "")


def notify(command: str, claim: dict) -> None:
    """Run the notify command for one claim. A failure is said on stderr; the watch goes on."""
    env = {**os.environ, "ITS_ID": claim["id"], "ITS_ATTENTION": claim["attention"], "ITS_STATE": claim["state"],
           "ITS_MESSAGE": message(claim)}
    try:
        proc = subprocess.run(command, shell=True, env=env, timeout=NOTIFY_TIMEOUT, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"its: --notify exited {proc.returncode} for {claim['id']}: {proc.stderr.strip()[:200]}",
                  file=sys.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"its: --notify failed for {claim['id']}: {exc}", file=sys.stderr)


def watch(pkg: Package, read: Callable[[bool], dict], show: Callable[[dict], None], *, interval: float = 2.0,
          fetch: bool = False, notify_command: str | None = None, sleep: Callable[[float], None] = time.sleep,
          clock: Callable[[], float] = time.monotonic, readings: int | None = None) -> int:
    """Show `read(fetch_now)`'s status each time what it reads changes, until interrupted (exit 0). `readings`
    stops after that many readings (for tests)."""
    seen: str | None = None
    groups: dict[str, str] | None = None
    last_read = last_fetch = None
    count = 0
    try:
        while readings is None or count < readings:
            now = clock()
            fetch_now = fetch and (last_fetch is None or now - last_fetch >= FETCH_EVERY)
            mark = fingerprint(pkg) if not fetch_now else None
            if fetch_now or mark != seen or last_read is None or now - last_read >= REFRESH:
                payload = read(fetch_now)
                if fetch_now:
                    last_fetch = now
                    mark = fingerprint(pkg)
                seen, last_read, count = mark, now, count + 1
                show(payload)
                claims = payload.get("claims") or []
                if notify_command:
                    for claim in entered(groups, claims):
                        notify(notify_command, claim)
                groups = {c["id"]: c.get("attention") for c in claims}
                if readings is not None and count >= readings:
                    break
            sleep(interval)
    except KeyboardInterrupt:
        pass
    return 0
