"""The lines a branch added or changed, per file, from `git diff -U0`.

`parse_diff` reads the diff text and is pure. `changed_lines` asks git: everything that differs between the merge
base with `base` and the working tree (so committed and uncommitted changes both count), plus every line of each
untracked file that git doesn't ignore.
"""
from __future__ import annotations

import codecs
import re
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _path(header: str) -> str | None:
    """The path in a `+++ b/<path>` line, or None for `/dev/null`."""
    raw = header[4:].rstrip("\n")
    if raw == "/dev/null":
        return None
    if raw.startswith('"') and raw.endswith('"'):
        raw = codecs.escape_decode(raw[1:-1].encode("latin-1"))[0].decode("utf-8")
    return raw[2:] if raw.startswith("b/") else raw


def parse_diff(text: str) -> dict[str, set[int]]:
    """Map each file in a unified diff to the 1-based lines its new side added or changed (context lines don't
    count). A file whose hunks only delete maps to an empty set; a deleted, binary or purely renamed file is left out."""
    out: dict[str, set[int]] = {}
    current: str | None = None
    target: set[int] = set()
    new_left = row = 0
    for line in text.splitlines():
        if new_left > 0:  # inside a hunk: every line is content, whatever it looks like
            if line.startswith("+"):
                target.add(row)
                row += 1
                new_left -= 1
            elif line.startswith(" "):  # context, when the diff was taken with some
                row += 1
                new_left -= 1
            continue  # a removed line; once the new side is used up, the rest can't be mistaken for a header
        if line.startswith("+++ "):
            current = _path(line)
            if current is not None:
                out.setdefault(current, set())
            continue
        hunk = _HUNK.match(line)
        if hunk and current is not None:
            target = out[current]
            row = int(hunk.group(1))
            new_left = int(hunk.group(2)) if hunk.group(2) is not None else 1
    return out


def _under(path: str, folder: str) -> bool:
    folder = folder.rstrip("/")
    return path == folder or path.startswith(folder + "/")


def filter_paths(changed: Mapping[str, set[int]], include: Sequence[str], exclude: Sequence[str],
                 suffix: str = ".py") -> dict[str, set[int]]:
    """The entries of `changed` that end in `suffix`, sit under one of `include` (any folder when it is empty) and
    under none of `exclude`."""
    return {path: set(lines) for path, lines in changed.items()
            if path.endswith(suffix)
            and (not include or any(_under(path, f) for f in include))
            and not any(_under(path, f) for f in exclude)}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=repo, check=True, capture_output=True,
                          encoding="utf-8").stdout


def changed_lines(repo: Path, base: str) -> dict[str, set[int]]:
    """The lines that differ from the merge base of HEAD and `base`, in the working tree of `repo`."""
    fork = _git(repo, "merge-base", base, "HEAD").strip()
    changed = parse_diff(_git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "-M", fork))
    for path in _git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0"):
        if not path:
            continue
        try:
            count = len((repo / path).read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            continue
        changed[path] = set(range(1, count + 1))
    return changed
