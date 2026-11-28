"""The done gate's checks, one pipeline for `its done`, `its land` and `its gate`.

Each of the three used to assemble the same steps on its own, and they drifted: land skipped red on parent for a
claim branch (G4), and `its gate` ran the branch's tip, not the merge land would test (G6). Now each builds the tree
to check and calls `run_checks`, which runs the same steps in the same order:

1. the plan: the item's Verify (always the integration branch's), then the test and lint commands, then the
   held-out tests where they run (`acceptance`, land and gate only);
2. in a throwaway worktree, the held-out view: the folders of items that aren't done are left out (or, for `its
   done`, the whole acceptance folder, as in an agent's own worktree), then `commands.setup`;
3. the checks;
4. what the test reports say about the checks that passed (`checks.result_findings`);
5. red on parent: do the branch's new and changed tests fail on the code it forked from?

The trees differ, and that is the point of each command: `its done` checks the agent's checkout (in place, or with
`--clean` a throwaway worktree of what a commit would hold), `its land` the merge into the integration branch, and
`its gate` the same merge, built the same way. The findings that come from the diff (`gate.inspect`) are refused
before any of this, by `refusal`.

This module also holds the git plumbing the three share: a snapshot of a checkout as a commit, a throwaway worktree,
and the merge land and gate test.
"""
from __future__ import annotations

import contextlib
import shutil
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

from . import claims as cl
from . import gate, gitx, heldout
from .backlog import BacklogItem
from .checks import RESULT_KINDS, Check, checks_for, result_findings, run_check
from .gating import changed_tests, red_on_parent
from .ids import META_FILES
from .linker import link_package
from .mirror import BACKLOG_JSON
from .package import Package
from .view import shown

IDENTITY = ("-c", "user.name=its", "-c", "user.email=its@localhost")  # for commits only `its` reads
# Ignored files that are never the work: caches and installed packages, by folder, and compiled Python.
CACHE_DIRS = frozenset({"__pycache__", "node_modules", "venv", "env", "site-packages", "dist-packages", "htmlcov",
                        "coverage", "dist", "build", "target"})
CACHE_SUFFIXES = (".pyc", ".pyo", ".egg-info", ".tsbuildinfo")


def verdict(reason: str | None, message: str, *, findings: list[dict] | None = None, checks: list[dict] | None = None,
            **more) -> dict:
    """What the pipeline says: `passed` with no `reason`, else why not (`check_failed`, or a gate refusal's code)."""
    return {"passed": reason is None, "reason": reason, "message": message, "findings": findings or [],
            "checks": checks or [], **more}


def refusal(inspection: gate.Inspection) -> dict | None:
    """The refusal for the diff's own findings (test changes first, since they matter most), or None."""
    blocking = inspection.blocking()
    if not blocking:
        return None
    tests = [f for f in blocking if f["kind"] in gate.TEST_KINDS]
    return verdict(gate.refusal(blocking), (tests or blocking)[0]["message"], findings=blocking)


def run_checks(pkg: Package, ident: str, inspection: gate.Inspection, item: BacklogItem, here: Path, *,
               tree: Path | None = None, acceptance: bool = False, done: set[str] | None = None,
               ignore: list[str] | tuple[str, ...] = (), keep_going: bool = False, red: bool = True,
               on_check: Callable[[Check], None] | None = None) -> dict:
    """Run the item's checks in `here` (the package folder of the tree being checked) and judge them.

    `tree` is the throwaway worktree `here` is in, if any: setup runs there, and the held-out folders are set up
    for it. `acceptance` adds the held-out tests, of the items in `done` (land and gate); without it the whole
    acceptance folder is left out of `tree`, as `its start --worktree` leaves it out of an agent's. `ignore` is for
    a check run in place (`its done` on a checkout that has the folder): the held-out folders pytest skips.
    `keep_going` runs every check after one fails (`its done`, so the agent sees all of them); land and gate stop at
    the first. `red` runs red on parent once the checks pass."""
    policy = inspection.policy
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    folder = prefix + policy.acceptance
    plan = checks_for(pkg, item, inspection.verify_command, policy.commands, acceptance=acceptance)
    held = None
    if tree is not None:
        try:
            held = heldout.show_for(tree, folder, done or set()) if acceptance else heldout.hide(tree, folder)
        except gitx.GitError as exc:
            return verdict("git_error", str(exc))
        if acceptance and (held is None or not held["runs"]):  # no held-out test of an item done there
            plan = [c for c in plan if c.name != "acceptance"]
        setup = policy.commands.get("setup")
        if setup and setup.strip() != "true" and plan:  # a fresh worktree has no installed dependencies yet
            prepared = run_check(Check("setup", setup), here, policy.run)
            if not prepared["passed"]:
                return verdict("check_failed", f"setup ({setup}) failed", checks=[prepared], held_out=held)
    checks: list[dict] = []
    for check in plan:
        if on_check:
            on_check(check)
        checks.append(run_check(check, here, policy.run, ignore=list(ignore)))
        if not checks[-1]["passed"] and not keep_going:
            break
    failed = [c for c in checks if not c["passed"]]
    if failed:
        owners = sorted({o for c in failed for o in heldout.failing_items(c, folder)})  # the test command may
        # run the held-out tests too: pytest collects the acceptance folder of every item done on the merge
        return verdict("check_failed", f"{', '.join(c['name'] for c in failed)} failed", checks=checks,
                       held_out=held, held_out_failed=owners or None)
    for finding in result_findings(checks, changed_tests(pkg, inspection)):
        inspection.add(finding)
    refused = [f for f in inspection.blocking() if f["kind"] in RESULT_KINDS]
    if refused:
        return verdict(gate.refusal(refused), refused[0]["message"], findings=refused, checks=checks, held_out=held)
    parent = red_on_parent(pkg, ident, inspection, inspection.verify_command) if red else None
    refused = [f for f in inspection.blocking() if f["kind"] == "tests_pass_on_parent"]
    if refused:
        return verdict(gate.refusal(refused), refused[0]["message"], findings=refused, checks=checks, held_out=held,
                       red_on_parent=parent)
    return verdict(None, f"{ident} passes the done gate", checks=checks, held_out=held, red_on_parent=parent)


# --- trees to check -------------------------------------------------------------------------------------------

@contextlib.contextmanager
def scratch(root: Path, commit: str, label: str = "tree") -> Iterator[tuple[Path, Path]]:
    """A throwaway worktree at `commit`, removed afterwards: (its top, the package folder in it). Raises
    gitx.GitError when git can't make one."""
    top = cl.toplevel(root)
    prefix = gitx.out(root, "rev-parse", "--show-prefix", check=False).strip()
    folder = Path(tempfile.mkdtemp(prefix=f"its-{label}-"))
    tree = folder / label
    proc = gitx.run(top, "worktree", "add", "--detach", "--quiet", str(tree), commit)
    if proc.returncode != 0:
        shutil.rmtree(folder, ignore_errors=True)
        raise gitx.GitError(f"couldn't create a worktree at {commit[:12]}: {proc.stderr.strip()}")
    try:
        yield tree, tree / prefix if prefix else tree
    finally:
        gitx.run(top, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(folder, ignore_errors=True)
        gitx.run(top, "worktree", "prune")


def snapshot(root: Path) -> str:
    """A commit of the checkout as `git add -A` would commit it: HEAD plus its tracked changes and its untracked
    files, without the files git ignores. Built in a copy of the index, so nothing in the checkout changes; the
    copy keeps the sparse checkout's hidden entries as they are. Raises gitx.GitError."""
    top = cl.toplevel(root)
    index = Path(gitx.out(top, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
    with tempfile.TemporaryDirectory(prefix="its-index-") as folder:
        copy = Path(folder) / "index"
        if index.is_file():
            shutil.copyfile(index, copy)
        env = {"GIT_INDEX_FILE": str(copy)}
        steps = [("add", "-A")] if index.is_file() else [("read-tree", "HEAD"), ("add", "-A")]
        for args in steps:
            proc = gitx.run(top, *args, extra_env=env)
            if proc.returncode != 0:
                raise gitx.GitError(f"couldn't snapshot the checkout: {proc.stderr.strip()}")
        tree = gitx.run(top, "write-tree", extra_env=env)
        if tree.returncode != 0:
            raise gitx.GitError(f"couldn't snapshot the checkout: {tree.stderr.strip()}")
    commit = gitx.run(top, *IDENTITY, "commit-tree", tree.stdout.strip(), "-p", "HEAD", "-m",
                      "its: the checkout as a commit would hold it")
    if commit.returncode != 0:
        raise gitx.GitError(f"couldn't snapshot the checkout: {commit.stderr.strip()}")
    return commit.stdout.strip()


def generated_files(pkg: Package) -> set[str]:
    """Files `its` regenerates, whose conflicts a merge resolves by regenerating them."""
    return {shown(pkg, rel) for rel in META_FILES} | {shown(pkg, BACKLOG_JSON)}


def merge_into(tree: Path, prefix: str, ref: str, message: str, generated: set[str], *,
               identity: bool = False) -> dict:
    """Merge `ref` into the throwaway worktree `tree`, regenerating its generated files: what `its land` keeps and
    `its gate` checks. {} on success, else why not (`conflict`, with `files`). `identity` commits as `its` (CI has
    no identity of its own; the merge is thrown away)."""
    who = IDENTITY if identity else ()
    merge = gitx.run(tree, *who, "merge", "--no-ff", "--no-edit", "-m", message, ref)
    if merge.returncode != 0:
        unresolved = gitx.run(tree, "diff", "--name-only", "--diff-filter=U").stdout.split()
        mine = [f[len(prefix):] if prefix and f.startswith(prefix) else f for f in unresolved]
        if not unresolved or any(f not in generated for f in mine):
            return {"reason": "conflict", "files": mine, "message": merge.stderr.strip() or merge.stdout.strip()}
        for f in unresolved:  # generated files: take ours, regenerate below
            gitx.run(tree, "checkout", "--ours", "--", f)
            gitx.run(tree, "add", "--", f)
        if gitx.run(tree, *who, "commit", "--no-edit", "--quiet").returncode != 0:
            return {"reason": "conflict", "files": mine}
    merged = Package.load(tree / prefix if prefix else tree)
    if link_package(merged):  # the merged docs may need fresh links and index
        gitx.run(tree, "add", "--all", "--", str(merged.planning_dir))
        gitx.run(tree, *who, "commit", "--quiet", "--amend", "--no-edit")
    return {}


def ignored_work(pkg: Package, inspection: gate.Inspection, touches: list[str]) -> list[str]:
    """Files on disk under the item's Touches or the test paths that git ignores, so a commit leaves them out and
    land never sees them: a test fixture named `*.log` under a `.gitignore` that has `*.log` (the round 5 user's
    G1). Caches, installed packages, dot-files and dot-folders are left out. Package-relative."""
    top = cl.toplevel(pkg.root)
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    globs = inspection.policy.test_paths or []
    listed = gitx.run(top, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", "--",
                      f":(top){prefix}" if prefix else ".")
    if listed.returncode != 0:
        return []
    found: list[str] = []
    for path in (p for p in listed.stdout.split("\0") if p):
        parts = path.rstrip("/").split("/")
        if any(p.startswith(".") or p in CACHE_DIRS or p.endswith(CACHE_SUFFIXES) for p in parts):
            continue
        local = path[len(prefix):] if prefix and path.startswith(prefix) else path
        if path.endswith("/"):  # a folder git ignores as a whole: look inside it, if it can hold the item's files
            if not (_in_scope(pkg, local + "x", touches, globs) or any(t.startswith(local) for t in touches)):
                continue
            inner = gitx.run(top, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", path)
            names = [p for p in inner.stdout.split("\0") if p] if inner.returncode == 0 else []
            for name in names:
                sub = name[len(prefix):] if prefix and name.startswith(prefix) else name
                if not any(p.startswith(".") or p in CACHE_DIRS or p.endswith(CACHE_SUFFIXES)
                           for p in sub.split("/")) and _in_scope(pkg, sub, touches, globs):
                    found.append(sub)
            continue
        if _in_scope(pkg, local, touches, globs):
            found.append(local)
    return sorted(set(found))[:20]


def _in_scope(pkg: Package, path: str, touches: list[str], globs: list[str]) -> bool:
    return gate.covered(path, touches) or gate.is_test_path(pkg, path, globs)
