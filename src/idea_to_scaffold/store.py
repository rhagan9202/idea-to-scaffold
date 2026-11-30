"""`its heldout`: the lead's held-out store, the held-out tests a clone of the repository doesn't have.

The acceptance folder (`tests/acceptance/<ID>/`) is left out of an agent's worktree by `its start --worktree`, but
a vendor's cloud agent (Copilot, Claude or Codex, on the `its brief` and `its adopt` path) clones the whole
repository and has it in its checkout. The store keeps an item's held-out tests in `refs/its/held-out` of a bare
repository of its own, in the repository's state folder (phase 20; it was a ref of the repository itself, which every
linked worktree shares, so an agent in one could `git show` the tests: round 6's H1). Its tree is laid out like the
acceptance folder (`T-2.1/test_x.py` for an item's tests, files outside an item's folder shared). It is pushed to the
remote's `refs/its/held-out`, which a clone doesn't fetch. `its land` and `its gate` write the store's files for
the items done on the merge into the throwaway worktree they check (`heldout.view`), so its tests run the same way
as the folder's.

- `its heldout add T-2.1 [FILE...]` stores files (by default every file in `tests/acceptance/T-2.1/` on disk),
  takes the ones from the acceptance folder off the disk (`--keep` leaves them, excluded from git), and pushes the
  store to the remote.
- `its heldout get T-2.1 [FILE...]` writes stored tests back into the acceptance folder, to edit and add again.
- `its heldout list` shows which items have held-out tests, and where: the store, the folder, or both.
- `its heldout rm T-2.1 [FILE...]` takes files (or the item's whole folder) out of the store.
- `its heldout move T-2.1` moves an item's committed folder into the store, in one commit on the integration
  branch. The tests stay in that branch's history, where a clone can still find them: change them, or write the
  next items' tests in the store from the start.

The remote's ref is held out from a clone, not from someone who asks for it: an agent whose token can read the
repository can fetch `refs/its/held-out` by name, and a vendor's cloud agent has such a token. So `its brief` warns
when the store's remote is the repository's own (`held_out_fetchable`): keep the store in a repository the agent
can't read (`gate.acceptance_remote`, and in CI the `ITS_HELD_OUT_REPO` variable and `ITS_HELD_OUT_TOKEN` secret).
"""
from __future__ import annotations

from pathlib import Path

from . import claims as cl
from . import gate, gitx, heldout, trust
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


def add(pkg: Package, ident: str | None, files: list[str], *, shared: bool = False, push: bool = True,
        keep: bool = False) -> dict:
    """`its heldout add`: store `files` as `ident`'s held-out tests (or, with `shared`, as files every item's tests
    share). With no files, every file in the item's acceptance folder on disk. The files stored from the acceptance
    folder are then taken off the disk, where an agent in a sibling worktree could read them (round 6's H1): `its
    heldout get` writes them back to edit. `keep` leaves them, excluded from git."""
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
    cleared = [] if keep else _clear(pkg, [p for p in paths if str(p) not in tracked
                                           and p.resolve().is_relative_to(folder.resolve())], content, folder)
    return {"schema": SCHEMA, "ok": True, "id": ident, "stored": sorted(content), "commit": commit,
            "changed": commit is not None, "tracked": tracked, "excluded": excluded, "cleared": cleared,
            "store_path": str(heldout.store_repo(pkg.root)), **_push(pkg, policy, push)}


def _clear(pkg: Package, paths: list[Path], content: dict[str, bytes], folder: Path) -> list[str]:
    """Delete the lead's copies of stored files from the checkout, each only if the store has exactly its content,
    and the folders that leaves empty. Returns what was deleted, package-relative."""
    gone = []
    for path in paths:
        rel = _store_path(path.resolve(), folder.resolve(), heldout.store_owner(
            path.resolve().relative_to(folder.resolve()).as_posix()))
        try:
            if content.get(rel) == path.read_bytes():
                path.unlink()
                gone.append(pkg.rel(path))
        except OSError:
            continue
    for path in sorted({p.parent for p in paths}, key=lambda d: len(d.parts), reverse=True):
        while path.resolve() != folder.resolve() and path.resolve().is_relative_to(folder.resolve()):
            try:
                if any(path.iterdir()):
                    break
                path.rmdir()
            except OSError:
                break
            path = path.parent
    return sorted(gone)


def get(pkg: Package, ident: str, files: list[str]) -> dict:
    """`its heldout get`: write `ident`'s stored tests (or the FILEs named, paths in its folder) back into the
    acceptance folder, excluded from git, to edit and `its heldout add` again."""
    _lead(pkg, "get")
    policy = _policy(pkg)
    stored = {p: b for p, b in heldout.store_files(pkg.root).items() if heldout.store_owner(p) == ident}
    if files:
        wanted = {f"{ident}/{f.strip('/')}" for f in files}
        stored = {p: b for p, b in stored.items() if any(p == w or p.startswith(w + "/") for w in wanted)}
    if not stored:
        raise WorkError("not_found", f"the held-out store has no tests for {ident}" + (
            f" named {', '.join(files)}" if files else ""), details={"id": ident})
    folder = pkg.root / policy.acceptance
    written = heldout.materialize(pkg.root, folder, {ident}, stored, from_store=True)
    top = Path(cl.toplevel(pkg.root)).resolve()
    excluded = _exclude(pkg, ["/" + (folder / ident).resolve().relative_to(top).as_posix() + "/"])
    return {"schema": SCHEMA, "ok": True, "id": ident, "written": [pkg.rel(folder / w) for w in written],
            "excluded": excluded}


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
    migrated = heldout.migrate(pkg.root, heldout.store_repo(pkg.root, create=True, move=False)) if cl.ref_exists(
        pkg.root, heldout.STORE_REF) else None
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
            "store_path": str(heldout.store_repo(pkg.root)),
            "fetched": fetched, "source": policy.acceptance_source, "run": policy.acceptance_run,
            "folder": prefix + policy.acceptance, "items": items, "shared": stored.get("", []),
            "remote": _remote(pkg, policy), "migrated": migrated}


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
        before = gitx.out(pkg.root, "rev-parse", "HEAD", check=False).strip()
        content = {p: heldout.blob(pkg.root, b) for p, b in files.items()}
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
    # the lead's own commit, on top of a trusted tip: trusted too, or the next land would refuse main (base_untrusted)
    trust.record(pkg.root, integration_branch(pkg), "HEAD", after=before or None, remote=remote_of(pkg))
    excluded = _exclude(pkg, [f"/{folder}/"])
    return {"schema": SCHEMA, "ok": True, "id": ident, "moved": sorted(content), "commit": stored,
            "branch_commit": gitx.out(pkg.root, "rev-parse", "HEAD").strip(), "excluded": excluded,
            "history": f"git log --oneline -- {folder}", **_push(pkg, policy, push)}
