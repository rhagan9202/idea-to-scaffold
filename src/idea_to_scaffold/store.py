"""`its heldout`: the lead's held-out store, the held-out tests a clone of the repository doesn't have.

The acceptance folder (`tests/acceptance/<ID>/`) is left out of an agent's worktree by `its start --worktree`, but
a vendor's cloud agent (Copilot, Claude or Codex, on the `its brief` and `its adopt` path) clones the whole
repository and has it in its checkout. The store keeps an item's held-out tests in a git ref of their own,
`refs/its/held-out`, that a clone doesn't fetch: its tree is laid out like the acceptance folder (`T-2.1/test_x.py`
for an item's tests, files outside an item's folder shared). `its land` and `its gate` write the store's files for
the items done on the merge into the throwaway worktree they check (`heldout.view`), so its tests run the same way
as the folder's.

- `its heldout add T-2.1 [FILE...]` stores files (by default every file in `tests/acceptance/T-2.1/` on disk) and
  pushes the store to the remote. Files it stored from the acceptance folder stay on disk for the lead to edit,
  and are added to `.git/info/exclude`, so they aren't committed by mistake.
- `its heldout list` shows which items have held-out tests, and where: the store, the folder, or both.
- `its heldout rm T-2.1 [FILE...]` takes files (or the item's whole folder) out of the store.
- `its heldout move T-2.1` moves an item's committed folder into the store, in one commit on the integration
  branch. The tests stay in that branch's history, where a clone can still find them: change them, or write the
  next items' tests in the store from the start.

The ref is held out from a clone, not from someone who asks for it: an agent whose token can read the repository can
fetch `refs/its/held-out` by name. To hold the tests out of its reach too, keep the store in a repository the agent
can't read (`gate.acceptance_remote`, and in CI the `ITS_HELD_OUT_REPO` variable and `ITS_HELD_OUT_TOKEN` secret).
"""
from __future__ import annotations

from pathlib import Path

from . import claims as cl
from . import gate, gitx, heldout
from .backlog import find_item, load_backlog
from .contract import SCHEMA, WorkError
from .locking import holding_lock
from .package import Package
from .view import integration_branch, on_base_checkout, remote_of, shown

SKIP_PARTS = frozenset({"__pycache__", ".pytest_cache", "node_modules"})


def _policy(pkg: Package) -> gate.Policy:
    return gate.Policy.of(gate.manifest_at(pkg, "HEAD") or pkg.manifest or {}, "HEAD")


def _lead(pkg: Package, what: str) -> None:
    if not cl.in_git(pkg.root):
        raise WorkError("not_git", "the held-out store is a git ref, so it needs a git repository")
    if not on_base_checkout(pkg):
        base = integration_branch(pkg)
        raise WorkError("not_on_base", f"run its heldout {what} on {base}, in the repository's main checkout: the "
                        "held-out tests are the lead's", details={"branch": cl.current_branch(pkg.root),
                                                                  "integration_branch": base})


def _remote(pkg: Package, policy: gate.Policy) -> str | None:
    return policy.acceptance_remote or remote_of(pkg)


def _push(pkg: Package, policy: gate.Policy, push: bool) -> dict:
    remote = _remote(pkg, policy) if push else None
    if remote is None:
        return {"pushed": None, "push_error": None}
    try:
        heldout.push_store(pkg.root, remote)
    except gitx.GitError as exc:
        return {"pushed": None, "push_error": str(exc)}
    return {"pushed": remote, "push_error": None}


def _item(pkg: Package, ident: str) -> None:
    find_item(load_backlog(pkg), ident)  # raises not_found


def _exclude(pkg: Package, patterns: list[str]) -> list[str]:
    """Add `patterns` (`/tests/acceptance/T-2.1/` for a folder) to .git/info/exclude, so the held-out files left on
    disk aren't committed by mistake."""
    target = Path(gitx.out(pkg.root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude").strip())
    try:
        lines = target.read_text(encoding="utf-8").splitlines() if target.is_file() else []
    except OSError:
        return []
    added = [p for p in dict.fromkeys(patterns) if p not in lines]
    if added:
        target.parent.mkdir(parents=True, exist_ok=True)
        text = "\n".join([*lines, "# its heldout: held-out tests kept in refs/its/held-out", *added]) + "\n"
        target.write_text(text, encoding="utf-8", newline="\n")
    return added


def add(pkg: Package, ident: str | None, files: list[str], *, shared: bool = False, push: bool = True) -> dict:
    """`its heldout add`: store `files` as `ident`'s held-out tests (or, with `shared`, as files every item's tests
    share). With no files, every file in the item's acceptance folder on disk."""
    _lead(pkg, "add")
    policy = _policy(pkg)
    folder = pkg.root / policy.acceptance
    if not shared:
        if not ident:
            raise WorkError("usage", "name the item: its heldout add <ID> [FILE...], or --shared FILE...")
        _item(pkg, ident)
    elif ident:
        files = [ident, *files]
        ident = None
    if not files:
        if shared:
            raise WorkError("usage", "name the shared files to store: its heldout add --shared FILE...")
        mine = folder / ident
        if not mine.is_dir():
            raise WorkError("not_found", f"there is no {shown(pkg, pkg.rel(mine))}/ to store; write the tests there "
                            f"or name them: its heldout add {ident} FILE...", details={"id": ident})
        paths = [p for p in sorted(mine.rglob("*")) if p.is_file() and not SKIP_PARTS & set(p.parts)
                 and p.suffix not in (".pyc", ".pyo")]
    else:
        paths = [Path(f) if Path(f).is_absolute() else Path.cwd() / f for f in files]
    content: dict[str, bytes] = {}
    for path in paths:
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise WorkError("not_found", f"can't read {path}: {exc.strerror or exc}", details={"id": ident}) from exc
        content[_store_path(path.resolve(), folder.resolve(), ident)] = data
    if not content:
        raise WorkError("not_found", "there were no files to store", details={"id": ident})
    with holding_lock(pkg):
        commit = heldout.store_write(pkg.root, content, [], f"its heldout add {ident or '--shared'}: "
                                     + ", ".join(sorted(content)))
    tracked = [str(p) for p in paths if gitx.run(pkg.root, "ls-files", "--error-unmatch", "--", str(p)).returncode == 0]
    top = Path(cl.toplevel(pkg.root)).resolve()
    patterns = []
    for path in paths:
        where = path.resolve()
        if str(path) in tracked or not where.is_relative_to(folder.resolve()):
            continue
        owner = heldout.store_owner(where.relative_to(folder.resolve()).as_posix())
        patterns.append("/" + ((folder / owner).resolve().relative_to(top).as_posix() + "/" if owner
                               else where.relative_to(top).as_posix()))
    excluded = _exclude(pkg, patterns) if patterns else []
    return {"schema": SCHEMA, "ok": True, "id": ident, "stored": sorted(content), "commit": commit,
            "changed": commit is not None, "tracked": tracked, "excluded": excluded, **_push(pkg, policy, push)}


def _store_path(path: Path, folder: Path, ident: str | None) -> str:
    """Where a file goes in the store: its place in the acceptance folder when it is in it, else the item's folder
    (or the top, for a shared file) under its own name."""
    if path.is_relative_to(folder):
        rel = path.relative_to(folder).as_posix()
        owner = heldout.store_owner(rel)
        if ident is None or owner == ident:
            return rel
    return f"{ident}/{path.name}" if ident else path.name


def remove(pkg: Package, ident: str, files: list[str], *, push: bool = True) -> dict:
    """`its heldout rm`: take `files` (paths in the item's folder), or the item's whole folder, out of the store."""
    _lead(pkg, "rm")
    policy = _policy(pkg)
    stored = heldout.store_items(heldout.store_files(pkg.root)).get(ident, [])
    gone = [f"{ident}/{f.strip('/')}" for f in files] if files else [ident]
    missing = [g for g in gone if not any(s == g or s.startswith(g + "/") for s in stored)]
    if missing:
        raise WorkError("not_found", f"the held-out store has no {', '.join(missing)}", details={"id": ident})
    with holding_lock(pkg):
        commit = heldout.store_write(pkg.root, {}, gone, f"its heldout rm {ident}: {', '.join(gone)}")
    return {"schema": SCHEMA, "ok": True, "id": ident, "removed": gone, "commit": commit, **_push(pkg, policy, push)}


def listing(pkg: Package, *, fetch: bool = False) -> dict:
    """`its heldout list`: the items with held-out tests, and where they are."""
    if not cl.in_git(pkg.root):
        raise WorkError("not_git", "the held-out store is a git ref, so it needs a git repository")
    policy = _policy(pkg)
    fetched = heldout.fetch_store(pkg.root, _remote(pkg, policy)) if fetch else None
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    base = integration_branch(pkg)
    ref = base if cl.ref_exists(pkg.root, f"refs/heads/{base}") else "HEAD"
    in_folder = heldout.item_folders(pkg.root, prefix + policy.acceptance, ref)
    stored = heldout.store_items(heldout.store_files(pkg.root))
    ids = sorted(set(in_folder) | {k for k in stored if k})
    items = [{"id": i, "where": [w for w, on in (("store", i in stored), ("folder", i in in_folder)) if on],
              "files": len(stored.get(i, []))} for i in ids]
    return {"schema": SCHEMA, "ok": True, "store": heldout.has_store(pkg.root), "ref": heldout.STORE_REF,
            "fetched": fetched, "source": policy.acceptance_source, "run": policy.acceptance_run,
            "folder": prefix + policy.acceptance, "items": items, "shared": stored.get("", []),
            "remote": _remote(pkg, policy)}


def move(pkg: Package, ident: str, *, push: bool = True) -> dict:
    """`its heldout move`: move `ident`'s committed acceptance folder into the store, in one commit on the
    integration branch. The files stay on disk, excluded from git, for the lead to edit."""
    _lead(pkg, "move")
    _item(pkg, ident)
    policy = _policy(pkg)
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    folder = f"{prefix}{policy.acceptance}{ident}"
    files = {p: b for p, b in heldout.folder_files(pkg.root, prefix + policy.acceptance).items()
             if heldout.store_owner(p) == ident}
    if not files:
        raise WorkError("not_found", f"{folder}/ isn't committed on {integration_branch(pkg)}; nothing to move",
                        details={"id": ident})
    if gitx.out(pkg.root, "diff", "--cached", "--name-only", check=False).strip():
        raise WorkError("dirty", "the index has staged changes; commit or unstage them first", details={"id": ident})
    with holding_lock(pkg):
        content = {p: heldout.store_blob(pkg.root, b) for p, b in files.items()}
        stored = heldout.store_write(pkg.root, content, [], f"its heldout move {ident}: from {folder}/")
        top = cl.toplevel(pkg.root)
        steps = [gitx.run(top, "rm", "-r", "-q", "--cached", "--", folder),
                 gitx.run(top, "commit", "-q", "-m", f"Move {ident}'s held-out tests to {heldout.STORE_REF}\n\n"
                          "A clone doesn't fetch the store, so an agent that clones the repository no longer has "
                          "them in its checkout.")]
    failed = next((s for s in steps if s.returncode != 0), None)
    if failed is not None:
        raise WorkError("git_error", f"couldn't take {folder}/ off {integration_branch(pkg)}: "
                        f"{(failed.stderr or failed.stdout).strip()}", details={"id": ident})
    excluded = _exclude(pkg, [f"/{folder}/"])
    return {"schema": SCHEMA, "ok": True, "id": ident, "moved": sorted(content), "commit": stored,
            "branch_commit": gitx.out(pkg.root, "rev-parse", "HEAD").strip(), "excluded": excluded,
            "history": f"git log --oneline -- {folder}", **_push(pkg, policy, push)}
