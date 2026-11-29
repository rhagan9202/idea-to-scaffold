"""Held-out acceptance tests, one folder per item.

The lead writes an item's held-out tests in `<acceptance_path>/<ID>/` (`tests/acceptance/T-2.1/` by default).
Files elsewhere in the acceptance folder are shared: fixtures and helpers, or tests that hold for the whole project.

- An agent's worktree never has the acceptance folder (`start.hide_acceptance`), and the gate refuses a branch that
  changes it.
- `its land` checks each merged result with the held-out tests of every item that is done on it, the landing item
  included, plus the shared files, and without the folders of items that aren't done yet. Two items landing in
  parallel can't fail on each other's held-out tests, whose code isn't merged yet: the deadlock of a single shared
  folder (B2). The folders are left out with a sparse checkout, so this works for any test runner.
- Elsewhere (`its done` in a checkout that has the folder, such as the plain flow on the integration branch), a check
  that runs pytest is told to `--ignore` the folders of items that aren't done.
"""
from __future__ import annotations

import posixpath
import re
from pathlib import Path

from . import gitx
from .backlog import BacklogItem

ITEM_DIR_RE = re.compile(r"^T-\d+\.\d+$")
FAILED_ITEM_RE = re.compile(r"(?:^|/)(T-\d+\.\d+)/")


def item_folders(checkout: Path, folder: str, ref: str = "HEAD") -> list[str]:
    """The IDs that have a held-out folder at `ref`: subfolders of `folder` (repository-relative) named for an item."""
    proc = gitx.run(checkout, "ls-tree", "-d", "--name-only", "--full-tree", ref, "--", folder.rstrip("/") + "/")
    if proc.returncode != 0:
        return []
    names = [posixpath.basename(line.rstrip("/")) for line in proc.stdout.splitlines() if line.strip()]
    return sorted(n for n in names if ITEM_DIR_RE.match(n))


def done_ids(items: list[BacklogItem]) -> set[str]:
    return {i.id for i in items if i.status == "done"}


def show_for(worktree: Path, folder: str, done: set[str]) -> dict | None:
    """Check `worktree` out without the held-out folders of items that aren't in `done`. Returns which folders are
    in and which are out, or None when there is no acceptance folder. Raises gitx.GitError if git can't do it."""
    names = item_folders(worktree, folder)
    if not names and not gitx.out(worktree, "ls-tree", "-d", "--name-only", "--full-tree", "HEAD", "--",
                                  folder.rstrip("/"), check=False):
        return None
    hidden = [n for n in names if n not in done]
    if hidden:
        patterns = ["/*", *[f"!/{folder.rstrip('/')}/{n}/" for n in hidden]]
        proc = gitx.run(worktree, "sparse-checkout", "set", "--no-cone", *patterns)
    else:
        proc = gitx.run(worktree, "sparse-checkout", "disable")
    if proc.returncode != 0:
        raise gitx.GitError(f"couldn't leave held-out tests out of {worktree}: {proc.stderr.strip()}")
    listed = gitx.out(worktree, "ls-files", "-v", "--full-name", "--", f":(top){folder}", check=False)
    files = any(line[:1] not in ("S", "s") for line in listed.splitlines() if line.strip())  # S: left out
    return {"folder": folder, "included": [n for n in names if n in done], "left_out": hidden, "runs": files}


def hide(worktree: Path, folder: str) -> None:
    """Leave the whole acceptance folder out of `worktree`, as `its start --worktree` leaves it out of an agent's:
    what `its done --clean` checks in. Raises gitx.GitError if git can't do it."""
    proc = gitx.run(worktree, "sparse-checkout", "set", "--no-cone", "/*", f"!/{folder.rstrip('/')}/")
    if proc.returncode != 0:
        raise gitx.GitError(f"couldn't leave held-out tests out of {worktree}: {proc.stderr.strip()}")


COUNTS = ("runner", "report", "tests", "passed", "failed", "errors", "skipped")


def redacted(check: dict, folder: str, acceptance: str | None = None) -> dict:
    """A failed held-out check as an agent may see it: how many tests failed and whose, but not their names or
    output, which hold the expected values. `its gate` prints this in CI, whose log the agent that pushed the branch
    can read (and an agent fixing a pull request until CI is green does read it). A test command that ran held-out
    tests too keeps the names of its other failing tests. `acceptance` is the folder package-relative, as a test
    report names it."""
    results = check.get("results")
    items = failing_items(check, folder)
    whose = f" of {', '.join(items)}" if items else ""
    others: list[str] = []
    if isinstance(results, dict) and results.get("report") and check.get("name") != "acceptance":
        failed = results.get("failed_tests") or []
        held = _held_out_tests(failed, (folder, acceptance or folder))
        others = [t for t in failed if t not in held]
        what = f"{len(held)} held-out test(s)"
    elif isinstance(results, dict) and results.get("report"):
        what = f"{results.get('failed', 0) + results.get('errors', 0)} of {results.get('tests', 0)} held-out test(s)"
    else:
        what = "the held-out tests"
    out = {**check, "held_out_hidden": True,
           "output": f"[its] {what}{whose} failed. Their names and output are hidden, because they hold the expected "
                     "values: re-read the item's requirements. The lead sees them with its gate --show-held-out."
                     + (f" Other failing tests: {', '.join(others)}." if others else "")}
    if isinstance(results, dict):
        out["results"] = {k: results[k] for k in COUNTS if k in results}
    return out


def shows_held_out(check: dict, *folders: str) -> bool:
    """Whether a failed check's output may show held-out tests' expected values: the acceptance check, or a test
    command that ran the held-out tests too (`pytest` collects the acceptance folder of every item done on the
    merge) and failed in one of them, or that wrote no report and names the folder in its output. `folders` are the
    acceptance folder as the report may name it (repository- and package-relative)."""
    if check.get("passed"):
        return False
    if check.get("name") == "acceptance":
        return True
    results = check.get("results") if isinstance(check.get("results"), dict) else {}
    if results.get("report"):
        return bool(_held_out_tests(results.get("failed_tests") or [], folders))
    return any(f.strip("/") in str(check.get("output") or "") for f in folders if f)


def _held_out_tests(tests: list[str], folders: tuple[str, ...]) -> list[str]:
    tails = {"/" + f.strip("/") + "/" for f in folders if f}
    return [t for t in tests if any(tail in "/" + t.split("::", 1)[0] for tail in tails)]


def ignored_folders(pkg_root: Path, acceptance: str, items: list[BacklogItem]) -> list[str]:
    """For a checkout that has the acceptance folder on disk: the package-relative held-out folders of items that
    aren't done, for pytest's `--ignore`."""
    base = pkg_root / acceptance
    if not base.is_dir():
        return []
    done = done_ids(items)
    return sorted(f"{acceptance.rstrip('/')}/{p.name}" for p in base.iterdir()
                  if p.is_dir() and ITEM_DIR_RE.match(p.name) and p.name not in done)


def failing_items(check: dict, folder: str) -> list[str]:
    """The items whose held-out tests a failed check's test report names."""
    tail = "/" + folder.strip("/") + "/"
    out = set()
    for test in (check.get("results") or {}).get("failed_tests", []):
        path = "/" + test.split("::", 1)[0]
        if tail in path or path.startswith(tail):
            match = FAILED_ITEM_RE.search(path[path.find(tail) + len(tail) - 1:])
            if match:
                out.add(match.group(1))
    return sorted(out)
