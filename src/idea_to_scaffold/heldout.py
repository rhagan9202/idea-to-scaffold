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
import tempfile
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


# --- the held-out store: tests a clone doesn't have -------------------------------------------------------------

STORE_REF = "refs/its/held-out"
SOURCES = ("store", "folder")  # gate.acceptance_source: where briefed and adopted items' held-out tests must live
RUNS = ("in-tree", "black-box")  # gate.acceptance_run: where the held-out tests run
BLACK_BOX_TOKEN = "{held_out}"  # in commands.acceptance: the folder the held-out tests are copied to


def store_files(root: Path, ref: str = STORE_REF) -> dict[str, str]:
    """The store's files, {path: blob}, paths relative to the acceptance folder (`T-2.1/test_x.py` for an item's,
    `conftest.py` for a shared one). {} when there is no store."""
    proc = gitx.run(root, "ls-tree", "-r", "-z", "--full-tree", ref)
    if proc.returncode != 0:
        return {}
    out: dict[str, str] = {}
    for entry in proc.stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and parts[1] == "blob" and path:
            out[path] = parts[2]
    return out


def store_owner(path: str) -> str | None:
    """The item a store path belongs to (`T-2.1/test_x.py` is T-2.1's), or None for a shared file."""
    head, sep, _ = path.partition("/")
    return head if sep and ITEM_DIR_RE.match(head) else None


def store_items(files: dict[str, str]) -> dict[str, list[str]]:
    """{item: its files} in the store; shared files are under ""."""
    out: dict[str, list[str]] = {}
    for path in sorted(files):
        out.setdefault(store_owner(path) or "", []).append(path)
    return out


def has_store(root: Path) -> bool:
    return gitx.run(root, "rev-parse", "--verify", "--quiet", STORE_REF + "^{commit}").returncode == 0


def store_write(root: Path, add: dict[str, bytes], remove: list[str], message: str) -> str | None:
    """Commit a new version of the store: the `add` files (path: content) written, the `remove` paths deleted (a
    path that names a folder, such as `T-2.1`, deletes every file under it). Returns the new commit, or None when
    nothing changed. Raises gitx.GitError."""
    parent = gitx.run(root, "rev-parse", "--verify", "--quiet", STORE_REF + "^{commit}").stdout.strip()
    files = store_files(root)
    gone = {p for p in files for r in remove if p == r.strip("/") or p.startswith(r.strip("/") + "/")}
    files = {p: b for p, b in files.items() if p not in gone}
    for path, content in add.items():
        blob = gitx.run(root, "hash-object", "-w", "--stdin", input=content, binary=True)
        if blob.returncode != 0:
            raise gitx.GitError(f"couldn't store {path}: {blob.stderr.decode(errors='replace').strip()}")
        files[path] = blob.stdout.decode().strip()
    with tempfile.TemporaryDirectory(prefix="its-store-") as folder:
        env = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
        # NUL-separated bytes: text written to a pipe on Windows ends each line with \r\n, and git takes the \r as
        # part of the path, which isn't valid there, so it skips the file ("Ignoring path") and the store comes out
        # empty.
        listing = b"".join(f"100644 {blob}\t{path}".encode() + b"\0" for path, blob in sorted(files.items()))
        staged = gitx.run(root, "update-index", "-z", "--index-info", input=listing, binary=True, extra_env=env)
        why = staged.stderr.decode("utf-8", "replace").strip()
        if staged.returncode != 0 or why:  # a path git ignored is a file missing from the store
            raise gitx.GitError(f"couldn't write the held-out store: {why or staged.returncode}")
        tree = gitx.run(root, "write-tree", extra_env=env)
    if tree.returncode != 0:
        raise gitx.GitError(f"couldn't write the held-out store: {tree.stderr.strip()}")
    tree_id = tree.stdout.strip()
    if parent and gitx.out(root, "rev-parse", parent + "^{tree}").strip() == tree_id:
        return None
    commit = gitx.run(root, *gitx.IDENTITY, "commit-tree", tree_id, *(("-p", parent) if parent else ()), "-m", message)
    if commit.returncode != 0:
        raise gitx.GitError(f"couldn't write the held-out store: {commit.stderr.strip()}")
    new = commit.stdout.strip()
    moved = gitx.run(root, "update-ref", "-m", message, STORE_REF, new, parent or "0" * 40)
    if moved.returncode != 0:
        raise gitx.GitError(f"couldn't move {STORE_REF}: {moved.stderr.strip()}")
    return new


def store_blob(root: Path, blob: str) -> bytes:
    return gitx.run(root, "cat-file", "blob", blob, binary=True).stdout


REMOTE_STORE_REF = "refs/its/remote/held-out"  # the remote's store, as fetched last


def fetch_store(root: Path, remote: str | None) -> str:
    """Bring the store up to date from `remote` (a remote's name or a URL): the local store moves to the remote's
    when it has none or the remote's is newer, and stays when it has changes the remote doesn't (not pushed yet).
    Returns what happened: `fetched`, `current`, `kept` (the local one is newer or diverged), `none` (no store on the
    remote) or `failed` (the remote couldn't be read, such as without credentials in CI)."""
    if not remote:
        return "failed"
    proc = gitx.run(root, "fetch", "--quiet", "--no-tags", remote, f"+{STORE_REF}:{REMOTE_STORE_REF}")
    if proc.returncode != 0:
        return "none" if "couldn't find remote ref" in proc.stderr else "failed"
    theirs = gitx.run(root, "rev-parse", "--verify", "--quiet", REMOTE_STORE_REF).stdout.strip()
    ours = gitx.run(root, "rev-parse", "--verify", "--quiet", STORE_REF).stdout.strip()
    if ours == theirs:
        return "current"
    if ours and gitx.run(root, "merge-base", "--is-ancestor", ours, theirs).returncode != 0:
        return "kept"
    moved = gitx.run(root, "update-ref", "-m", f"its: {STORE_REF} from {remote}", STORE_REF, theirs, ours or "0" * 40)
    return "fetched" if moved.returncode == 0 else "failed"


def push_store(root: Path, remote: str) -> None:
    """Push the store to `remote`. Raises gitx.GitError when the remote refuses, such as when someone else's
    version is newer there: fetch it (`its heldout list --fetch`) and add again."""
    proc = gitx.run(root, "push", "--quiet", remote, f"{STORE_REF}:{STORE_REF}")
    if proc.returncode != 0:
        raise gitx.GitError(f"couldn't push the held-out store to {remote}: {proc.stderr.strip()}")


def materialize(root: Path, dest: Path, done: set[str], files: dict[str, str] | None = None) -> list[str]:
    """Write the store's files for the items in `done`, and its shared files, into `dest` (the acceptance folder of a
    throwaway worktree, or the black-box folder). Returns the paths written, relative to `dest`."""
    files = store_files(root) if files is None else files
    written = []
    for path, blob in sorted(files.items()):
        owner = store_owner(path)
        if owner is not None and owner not in done:
            continue
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(store_blob(root, blob))
        written.append(path)
    return written


def folder_files(root: Path, folder: str, ref: str = "HEAD") -> dict[str, str]:
    """The acceptance folder's committed files at `ref`, {path relative to the folder: blob}."""
    base = folder.rstrip("/") + "/"
    proc = gitx.run(root, "ls-tree", "-r", "-z", "--full-tree", ref, "--", base)
    out: dict[str, str] = {}
    if proc.returncode != 0:
        return out
    for entry in proc.stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and parts[1] == "blob" and path.startswith(base):
            out[path[len(base):]] = parts[2]
    return out


def clear(tree: Path, folder: str) -> None:
    """Remove what isn't committed from the acceptance folder of the throwaway worktree `tree`: store files written
    for an earlier check, and the caches its run left. A worktree moved to another commit (land's check of the
    integration branch on its own) keeps untracked files, so without this an item's own held-out tests, written for
    the merged result, ran again on the base and failed there as if the base were broken (round 6 B1)."""
    proc = gitx.run(tree, "clean", "-ffdxq", "--", f":(top){folder}")
    if proc.returncode != 0:
        raise gitx.GitError(f"couldn't clear the held-out folder of {tree}: {proc.stderr.strip()}")


def view(tree: Path, folder: str, done: set[str], *, store: bool = True, black_box: Path | None = None) -> dict | None:
    """Set up the held-out tests in the throwaway worktree `tree` for the items in `done`: the folders of items that
    aren't done are left out (`show_for`), and the store's files for done items are written into the acceptance
    folder. With `black_box` (a folder outside the tree), every held-out test is copied there instead and the tree
    keeps none of the items' tests, so nothing in the branch (a conftest.py, a plugin it registers) is around them when
    they run.
    Returns what is in and out, or None when there are no held-out tests. Raises gitx.GitError."""
    clear(tree, folder)
    stored = store_files(tree) if store else {}
    if black_box is not None:
        held = show_for(tree, folder, set())  # no item's tests stay in the tree
        committed = folder_files(tree, folder)
        copied = materialize(tree, black_box, done, committed)
        copied += [p for p in materialize(tree, black_box, done, stored) if p not in copied]
        if held is None and not stored:
            return None
        owners = sorted({o for p in copied if (o := store_owner(p))})
        every = {o for p in (*committed, *stored) if (o := store_owner(p))}
        return {"folder": folder, "included": owners, "left_out": sorted(every - set(owners)),
                "store": sorted({o for p in stored if (o := store_owner(p)) and o in done}),
                "black_box": str(black_box), "runs": bool(copied)}
    held = show_for(tree, folder, done)
    if not stored:
        return held
    written = materialize(tree, tree / folder, done, stored)
    owners = sorted({o for p in written if (o := store_owner(p))})
    base = held or {"folder": folder, "included": [], "left_out": [], "runs": False}
    left = sorted(set(base["left_out"]) | {o for p in stored if (o := store_owner(p)) and o not in done})
    return {**base, "included": sorted(set(base["included"]) | set(owners)), "left_out": left, "store": owners,
            "runs": base["runs"] or bool(written)}
