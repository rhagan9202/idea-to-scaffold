"""The pin: which `its` a scaffolded repository's CI installs.

A new repository's CI installs the same `its` that scaffolded it, so its checks keep the same rules until someone
moves the pin. An install from git (`uv tool install git+…@v0.9.0b1`) pins the commit that tag named; an install of
a release's wheel or sdist pins the release's tag; a checkout pins its HEAD, when that is clean and pushed.

`installed_commit` and `release_tag` are pure. `checkout_commit` asks git through the `git` it is given.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from .upgrade import parse_version

Git = Callable[..., "str | None"]  # git(*args): the command's output without its last newline, or None when it failed


def installed_commit(direct_url: str | None) -> str | None:
    """The commit an install from git was built from. `direct_url` is the text of the install's `direct_url.json`
    (None without one); anything but a record of a git install gives None."""
    if not direct_url:
        return None
    try:
        record = json.loads(direct_url)
    except ValueError:
        return None
    info = record.get("vcs_info") if isinstance(record, dict) else None
    commit = info.get("commit_id") if isinstance(info, dict) else None
    return commit if isinstance(commit, str) and commit else None


def same_repository(origin: str, repo: str) -> bool:
    """Whether the remote `origin` (https or ssh, with or without `.git`) is the GitHub repository `repo`."""
    name = repo.removeprefix("https://github.com/")
    return origin.removesuffix(".git").rstrip("/").replace(":", "/").endswith("/" + name)


def checkout_commit(git: Git, repo: str) -> str | None:
    """The HEAD of the checkout `git` runs in, when CI could install it: the checkout's origin is `repo`, no
    tracked file is changed, and the commit is on a branch that has been pushed."""
    if not same_repository(git("remote", "get-url", "origin") or "", repo):
        return None
    if git("status", "--porcelain", "--untracked-files=no") != "":
        return None
    head = git("rev-parse", "HEAD")
    if not head:
        return None
    return head if git("branch", "-r", "--contains", head) else None


def release_tag(direct_url: str | None, installed_version: str | None, version: str) -> str | None:
    """The tag of the release this `its` is, when it was installed from that release's wheel or sdist: there is an
    install (`installed_version`) with no `direct_url.json`, it is the running code (`version`), and the version
    is a release, not a development or local build."""
    if direct_url or installed_version is None or installed_version != version:
        return None
    release = parse_version(version)
    return None if release is None or version.startswith("v") else f"v{version}"
