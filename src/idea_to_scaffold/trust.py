"""Which commits on the integration branch `its` trusts, so that `its land` notices a main that moved without it.

A linked worktree shares its refs with the lead's checkout, so an agent can run `git update-ref refs/heads/main
<commit>` and move main past the gate (the round 4 review's S2). The gate reads its rules from main too (Verify,
Touches, the test commands, the waivers), so a moved main can also weaken the rules for the next land.

A commit on the integration branch is trusted when either:

- it is on the remote's copy of the branch: pushed work, which a protected branch on the remote guards. The
  remote is asked (`git ls-remote`), not the local `refs/remotes/origin/main`, which lives in the same ref store as
  the agent's worktree and moves as easily as main (the round 5 review's T1). Only commits that aren't behind a
  recorded tip need asking, so this costs a network call only when main moved without `its`; or
- it is behind a tip that `its` recorded itself in the lead's checkout: the result of a land, a waiver, or a
  planning commit (`promote`, `renumber`, `block --commit`, ...). A commit `its` makes on top of untrusted work is
  not recorded, so it can't vouch for that work.

The record lives in the per-user state folder (`locking.state_dir`), which the agent's sandbox can't write. With no
record yet, the branch's tip is trusted as it is (trust on first use). The record fails closed (the round 6 review's
T2b): a record that is there but can't be read (code that land ran turned it into a folder) is `RecordUnreadable`,
and so is a missing record for a branch `its` has recorded before, which it marks outside the state folder with a
ref, `refs/its/trusted/<branch>`. Land refuses (`trust_record_unreadable`) and status warns, instead of trusting the
branch's tip as if it were the first use. A record that can't be written after a land is reported, not skipped.

`its land` refuses (`base_untrusted`) while the integration branch has a commit that is neither, and lists them;
after a person has looked, `--accept-base` trusts them. `its status` warns (`main_moved`). A commit the lead made by
hand on main counts as untrusted until it is pushed or accepted: from inside git, nothing tells it apart from one
an agent made.

**The repository's git config** is shared by every worktree too, and git runs programs it names on its own: a
smudge filter when `land` checks a merge out, a merge driver, a textconv, an SSH command or credential helper when
it pushes (the round 5 review's T3; `gitx` already turns hooks and fsmonitor off). It also says where the remote
is, which the trust rule above asks. So `land` records the config keys that name a program or a remote (`GUARDED`,
local and worktree scope, includes followed) and the repository's `info/attributes`, as digests, and refuses
(`repo_config_changed`) when they change, naming the keys, until a person has looked and runs `--accept-base`. On
first use nothing is recorded yet, so a key that runs a program (`RUNS`), or an `info/attributes` file, is refused
the same way once. Config outside the repository (`~/.gitconfig`) is the lead's own and isn't read.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import gitx
from .locking import LockTimeout, git_common_dir, lock_path, locked, state_dir, write_json

FILE = "trust.json"
WAIVERS = "#waivers"  # the key suffix for the commits its waive made
CONFIG = "#repo-config"  # the key for the recorded digests of the repository's git config
# Config keys that make git run a program, on its own, during the commands land runs (checkout, merge, push)
RUNS = re.compile(r"^(filter\..+\.(smudge|clean|process)|merge\..+\.driver|diff\..+\.(textconv|command)|diff\.external"
                  r"|credential\.(.+\.)?helper|gpg\.(.+\.)?program|include\.path|includeif\..+\.path"
                  r"|core\.(sshcommand|askpass|gitproxy|attributesfile)|remote\..+\.(uploadpack|receivepack|vcs)"
                  r"|uploadpack\.packobjectshook)$")
# ... plus the keys that say where the remote is and how commits are signed
GUARDED = re.compile(RUNS.pattern[:-2] + r"|remote\..+\.(url|pushurl)|url\..+\.(insteadof|pushinsteadof)"
                     r"|(commit|tag)\.gpgsign)$")
ATTRIBUTES = "info/attributes"
LIMIT = 200  # tips kept per branch, newest last
LIST_LIMIT = 20
MARKER = "refs/its/trusted/"  # + the branch: the newest tip recorded, kept outside the state folder


class RecordUnreadable(Exception):
    """The trust record is there but can't be read, or is gone though `its` recorded the branch before."""
REMOTE_TIMEOUT = 30  # seconds to wait for `git ls-remote`


def _file(cwd: Path) -> Path | None:
    folder = state_dir(cwd)
    return folder / FILE if folder else None


def _load(path: Path | None, *, strict: bool = False) -> dict[str, list[str]]:
    """The record, {} when there is none. `strict` raises RecordUnreadable for one that is there but isn't a readable
    JSON object."""
    if path is None or not (path.exists() or path.is_symlink()):
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if strict:
            raise RecordUnreadable(f"{path} can't be read ({exc.__class__.__name__}: {exc})") from exc
        return {}
    if not isinstance(data, dict):
        if strict:
            raise RecordUnreadable(f"{path} isn't a JSON object")
        return {}
    return {str(k): [str(t) for t in v if isinstance(t, str)] for k, v in data.items() if isinstance(v, list)}


def tips(cwd: Path, branch: str, *, strict: bool = False) -> list[str]:
    """The recorded tips of `branch`. `strict` fails closed: RecordUnreadable when the record can't be read, or has
    nothing for a branch `its` marked as recorded before."""
    path = _file(cwd)
    known = _load(path, strict=strict).get(branch, [])
    if strict and not known and not branch.endswith(WAIVERS):
        marker = gitx.out(cwd, "rev-parse", "--verify", "--quiet", MARKER + branch, check=False).strip()
        if marker:
            raise RecordUnreadable(f"its recorded {branch} as trusted before ({MARKER}{branch} is {marker[:12]}), "
                                   f"but {path or 'the state folder'} has no record of it now")
    return known


def _commit(cwd: Path, ref: str) -> str | None:
    return gitx.out(cwd, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False) or None


def untrusted(cwd: Path, branch: str, ref: str = "HEAD", remote: str | None = None,
              report: dict | None = None) -> list[str] | None:
    """The commits on `ref` that aren't trusted, newest first, as "<short sha> <subject>" (at most LIST_LIMIT, the
    last line saying how many more). None when nothing is recorded for `branch` yet: the caller trusts it on first
    use. When some commit isn't behind a recorded tip and there is a `remote`, the remote is asked for its copy of
    the branch; `report["remote"]` then says what it answered: the commit, or None when it couldn't be reached or
    has no such branch. Raises RecordUnreadable when the record can't vouch for anything (`tips`, strict)."""
    known = tips(cwd, branch, strict=True)
    if not known:
        return None
    lines = _not_behind(cwd, ref, known)
    if lines and remote:
        tip = remote_tip(cwd, remote, branch)
        if report is not None:
            report["remote"] = tip
        if tip and _commit(cwd, tip):  # a commit the remote has that isn't here can't vouch for anything here
            lines = _not_behind(cwd, ref, [*known, tip])
    if len(lines) > LIST_LIMIT:
        lines = lines[:LIST_LIMIT] + [f"... and {len(lines) - LIST_LIMIT} more"]
    return lines


def _not_behind(cwd: Path, ref: str, tips_: list[str]) -> list[str]:
    proc = gitx.run(cwd, "rev-list", "--ignore-missing", "--oneline", ref, "--not", *tips_)
    if proc.returncode != 0:
        raise gitx.GitError(proc.stderr.strip() or f"git rev-list {ref} failed")
    return [line for line in proc.stdout.splitlines() if line.strip()]


def remote_tip(cwd: Path, remote: str, branch: str) -> str | None:
    """The commit `remote` has for `branch`, asked of the remote itself; None when it can't be reached in
    REMOTE_TIMEOUT seconds or has no such branch."""
    proc = gitx.run(cwd, "ls-remote", "--heads", remote, f"refs/heads/{branch}", timeout=REMOTE_TIMEOUT)
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if name.strip() == f"refs/heads/{branch}" and sha.strip():
            return sha.strip()
    return None


def note_waiver(cwd: Path, branch: str, commit: str) -> None:
    """Remember a commit `its waive` made on `branch`. It vouches for nothing behind it, unlike a tip: on the plain
    flow the agent's own commits sit below it. Best effort."""
    _update(cwd, f"{branch}{WAIVERS}", commit)


def last_waiver(cwd: Path, branch: str, since: str, ref: str = "HEAD", look: int = 20) -> str | None:
    """The newest commit `its waive` made on `branch` that is on `ref` and not behind `since` (an item's start on
    the plain flow, where the agent commits on the integration branch itself). Only the newest `look` are tried."""
    for commit in reversed(tips(cwd, f"{branch}{WAIVERS}")[-look:]):
        if gitx.ok(cwd, "merge-base", "--is-ancestor", commit, ref) and gitx.ok(
                cwd, "merge-base", "--is-ancestor", since, commit):
            return commit
    return None


def record(cwd: Path, branch: str, ref: str = "HEAD", *, after: str | None = None,
           remote: str | None = None) -> bool:
    """Trust `ref` (and everything behind it) on `branch`. With `after`, the tip before `its` made the commit, only
    if that tip was trusted already, so a commit made on top of untrusted work doesn't vouch for it. Best effort: an
    unwritable state folder (an agent's sandbox) records nothing. Returns whether it recorded."""
    path = _file(cwd)
    commit = _commit(cwd, ref)
    if path is None or commit is None:
        return False
    if after is not None:
        try:
            left = untrusted(cwd, branch, after, remote)
        except (RecordUnreadable, gitx.GitError):
            return False
        if left:  # None (nothing recorded yet) is first use: trusted
            return False
    if not _update(cwd, branch, commit):
        return False
    gitx.run(cwd, "update-ref", MARKER + branch, commit)
    return True


def _update(cwd: Path, key: str, commit: str) -> bool:
    return _change(cwd, lambda data: data.__setitem__(key, ([t for t in data.get(key, []) if t != commit]
                                                            + [commit])[-LIMIT:]))


def _store(cwd: Path, key: str, values: list[str]) -> bool:
    return _change(cwd, lambda data: data.__setitem__(key, list(values)))


def _change(cwd: Path, change) -> bool:
    """Read, change and write the trust record under the repository's lock, so two writers can't lose an update.
    Best effort: False when the state folder can't be written (an agent's sandbox)."""
    path = _file(cwd)
    if path is None:
        return False
    try:
        with locked(lock_path(cwd)):
            data = _load(path)
            change(data)
            write_json(path, data)
    except (OSError, LockTimeout):
        return False
    return True


# --- the repository's git config ---------------------------------------------------------------------------------

def config_digests(cwd: Path) -> list[str]:
    """`<scope>:<key>=<digest of its value>` for each GUARDED key of the repository's own config (local and
    worktree scope, includes followed), and `info/attributes=<digest>` when that file has content. Values are
    digested, not kept: some (an extra HTTP header) are credentials."""
    proc = gitx.run(cwd, "config", "--list", "--null", "--show-scope", "--includes")
    out = set()
    if proc.returncode == 0:
        fields = proc.stdout.split("\0")
        for scope, entry in zip(fields[0::2], fields[1::2], strict=False):
            key, _, value = entry.partition("\n")
            if scope in ("local", "worktree") and GUARDED.match(key.lower()):
                out.add(f"{scope}:{key.lower()}={_digest(value)}")
    common = git_common_dir(cwd)
    try:
        text = (common / ATTRIBUTES).read_text(encoding="utf-8", errors="replace") if common else ""
    except OSError:
        text = ""
    if text.strip():
        out.add(f"{ATTRIBUTES}={_digest(text)}")
    return sorted(out)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def config_changes(cwd: Path) -> list[str]:
    """The guarded config keys (and `info/attributes`) that differ from what `record_config` last recorded, by name;
    with nothing recorded yet, the ones that run a program. Empty when there is nothing to look at."""
    now = config_digests(cwd)
    data = _load(_file(cwd))
    if CONFIG not in data:
        return sorted({_name(e) for e in now if _name(e) == ATTRIBUTES or RUNS.match(_name(e).split(":", 1)[-1])})
    before = set(data[CONFIG])
    return sorted({_name(e) for e in set(now) ^ before})


def _name(entry: str) -> str:
    return entry.rsplit("=", 1)[0]


def record_config(cwd: Path) -> bool:
    """Record the repository's guarded config as it is now (after a person has looked, or when nothing changed).
    Best effort, like `record`."""
    return _store(cwd, CONFIG, config_digests(cwd))
