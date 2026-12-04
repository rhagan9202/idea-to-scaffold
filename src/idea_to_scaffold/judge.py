"""Where the checks run: the `CheckRunner` boundary under `pipeline.py`.

A check runs the branch's code, and before phase 20 it ran it in the throwaway git worktree that land and gate
built the merge in. That worktree is linked to the lead's repository: `git` run from inside it reads the lead's refs
(the held-out store, `refs/its/held-out`), its config and its state folder, which is named after the repository's git
folder (`locking.state_dir`). And the checks shared it: a check that rewrote a file passed every check after it
(round 6's F4, which phase 19 caught after the fact with `tree_changed_by_check`).

A runner owns the tree a check runs in, and `run(check, settings, ...)` returns the check's result. There are two:

- `InPlace`: the check runs where it is given. `its done` on the agent's own checkout uses it, and so does a
  project that sets `gate.check_tree: worktree` (the old way, for a test suite that needs the repository's history).
- `ScratchTree`, the default for every throwaway tree (land, gate, `done --clean`): the files the built tree has
  checked out, and the held-out tests set up in it, are copied into a fresh folder with a git repository of its own,
  one commit and no remote. `git` from inside it reaches nothing of the lead's: no held-out store, no other branch,
  no state folder (a different git folder is a different state folder). Setup runs there. Before each check the
  committed code and test configuration are made read-only, and after it they are writable again, the tree is
  compared with its commit, and what the check changed is put back (`tree_changed_by_check`), so every check starts
  from the same files.

A scratch tree's checks also run in a sandbox (`sandbox.py`, `gate.sandbox`): no network, no other process to see
or outlive, and the lead's folders hidden. What a runner doesn't do: keep code in the test process from writing the
test report itself. For held-out tests the
answer to the last is `gate.acceptance_run: oracle` (`heldout.py`): the tests drive the program from outside and
never import it. The report folder is outside the check tree, and `its` reads it after the process ends.
"""
from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from . import gitx, tamper
from .apps import Program
from .checks import Check, Settings, run_check
from .sandbox import Sandbox, for_lead

TREES = ("scratch", "worktree")  # gate.check_tree: where land's and gate's checks run
WRITE = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
CACHES = frozenset({"__pycache__", ".pytest_cache", "node_modules"})


class CheckRunner:
    """Runs checks in a tree it owns: `top` is the tree, `here` the package folder in it."""
    name = "runner"

    def __init__(self, top: Path | None, here: Path, sandbox: Sandbox | None = None):
        self.top = top
        self.here = here
        self.sandbox = sandbox
        self.box: Path | None = None  # the held-out tests' black-box folder: hidden from every check but theirs

    def run(self, check: Check, settings: Settings | None = None, *, ignore: list[str] = (),
            black_box: Path | None = None, oracle: str | None = None, hide: list[Path] | tuple[Path, ...] = (),
            app: Sequence[Program] = ()) -> dict:
        """`hide`: more folders the check mustn't see, in the sandbox; `box` is hidden from every check but the one
        it is the black-box folder of. `app`: the programs to have running for it (`gate.app`)."""
        where = self.folder_of(check)
        if where is None:
            return no_folder(check)
        return run_check(check, where, settings, ignore=list(ignore), black_box=black_box, oracle=oracle,
                         sandbox=self.sandbox, hide=[*hide, *self.hidden(black_box)], app=app)

    def folder_of(self, check: Check) -> Path | None:
        """Where `check` runs: the package folder, or its component's folder inside it (None when the tree has no
        such folder)."""
        if not check.folder:
            return self.here
        where = self.here / check.folder
        return where if where.is_dir() else None

    def hidden(self, black_box: Path | None = None) -> list[Path]:
        """What a check other than the held-out one mustn't see beyond the sandbox's own list: `box`."""
        return [self.box] if self.box is not None and black_box is None else []

    def setup(self, command: str, settings: Settings | None = None, hide: list[Path] | tuple[Path, ...] = (), *,
              name: str = "setup", folder: str = "") -> dict:
        """Setup has the network, to install dependencies, even in a sandbox without it. A component's setup
        (`name` is `web:setup`) runs in its `folder`."""
        check = Check(name, command, folder)
        where = self.folder_of(check)
        if where is None:
            return no_folder(check)
        return run_check(check, where, settings, sandbox=self.sandbox, hide=[*hide, *self.hidden()], network=True)

    def lock(self) -> None:
        """Make the tree's code read-only for the next check."""

    def unlock(self) -> None:
        """Make it writable again, for `its` to put files back or mutate them."""

    def close(self) -> None:
        pass

    def __enter__(self) -> CheckRunner:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def no_folder(check: Check) -> dict:
    """The result of a check whose component's folder isn't in the tree: it fails, and says which folder."""
    return {"name": check.name, "command": check.command, "exit_code": 127, "passed": False,
            "output": f"[its] {check.name} runs in {check.folder}/, which isn't a folder in the tree being checked "
                      "(package.yaml's components name it)"}


class InPlace(CheckRunner):
    """The check runs where it is given: the agent's checkout, or the worktree land built (`gate.check_tree:
    worktree`)."""
    name = "in-place"


class ScratchTree(CheckRunner):
    """A copy of what the worktree `source` has checked out, in a folder of its own with a repository of its own:
    see the module docstring. `prefix` is the package folder's path in it ("" at the top). Raises gitx.GitError when
    the copy can't be made."""
    name = "scratch"

    def __init__(self, source: Path, prefix: str = "", keep: list[str] | tuple[str, ...] = (),
                 sandbox: Sandbox | None = None):
        self.folder = Path(tempfile.mkdtemp(prefix="its-check-"))
        top = self.folder / "tree"
        super().__init__(top, top / prefix if prefix else top, sandbox)
        self.locked: list[Path] = []
        try:
            self._copy(source, top, keep)
        except BaseException:
            self.close()
            raise

    def _copy(self, source: Path, top: Path, keep: list[str] | tuple[str, ...]) -> None:
        """The files `source` has checked out, its untracked files that git doesn't ignore, and everything in the
        `keep` folders (the acceptance folder, where the store's tests were written: an agent's worktree may have
        `.git/info/exclude` ignore it, and the exclude file is shared), then one commit of them all."""
        listed = gitx.run(source, "ls-files", "-z", "-t", "--cached", "--others", "--exclude-standard")
        if listed.returncode != 0:
            raise gitx.GitError(f"couldn't list the files of {source}: {listed.stderr.strip()}")
        top.mkdir(parents=True)
        for entry in listed.stdout.split("\0"):
            tag, _, path = entry.partition(" ")
            if not path or tag == "S":  # S: left out of the sparse checkout (held-out tests of items not done)
                continue
            src, dest = source / path, top / path
            if src.is_dir() and not src.is_symlink():  # a submodule: its own repository, not copied
                continue
            if not (src.is_file() or src.is_symlink()):
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest, follow_symlinks=False)
        for folder in keep:
            base = source / folder
            if base.is_dir():
                for src in sorted(base.rglob("*")):
                    rel = src.relative_to(source)
                    if (src.is_file() or src.is_symlink()) and not any(p in CACHES for p in rel.parts):
                        (top / rel).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, top / rel, follow_symlinks=False)
        steps = [("init", "--quiet"), ("add", "--all", "--force", "--", "."),
                 (*gitx.IDENTITY, "commit", "--quiet", "--allow-empty", "--no-verify", "-m",
                  "its: the tree the checks run in")]
        for args in steps:
            proc = gitx.run(top, *args)
            if proc.returncode != 0:
                raise gitx.GitError(f"couldn't make the tree the checks run in: {proc.stderr.strip()}")

    def lock(self) -> None:
        """Committed code and test configuration read-only: a check that writes over them fails at once, rather
        than passing the checks after it. Data files stay writable (a test may write next to them)."""
        self.unlock()
        listed = gitx.out(self.top, "ls-files", "-z", check=False).split("\0")
        for path in listed:
            if not path or not (tamper.is_code(path) or tamper.is_test_config(path)):
                continue
            target = self.top / path
            try:
                mode = target.lstat().st_mode
                if stat.S_ISREG(mode):
                    target.chmod(mode & ~WRITE)
                    self.locked.append(target)
            except OSError:
                continue

    def unlock(self) -> None:
        for target in self.locked:
            try:
                target.chmod(target.lstat().st_mode | stat.S_IWUSR)
            except OSError:
                continue
        self.locked = []

    def close(self) -> None:
        self.unlock()

        def writable(func, path, _exc) -> None:  # a read-only file a check left (Windows won't delete one)
            try:
                os.chmod(path, stat.S_IWUSR | stat.S_IRUSR | stat.S_IXUSR)
                func(path)
            except OSError:
                pass
        handler = {"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}
        shutil.rmtree(self.folder, **handler)


def for_tree(tree: Path | None, here: Path, how: str = "scratch", keep: list[str] | tuple[str, ...] = (), *,
             lead: Path | None = None, sandbox_mode: str = "off", network: bool = False) -> CheckRunner:
    """The runner for checks in `here`: a scratch tree copied from the throwaway worktree `tree` (`how` is the
    project's `gate.check_tree`; `keep`, repository-relative folders copied whole), else in place. A scratch tree's
    checks run in a sandbox (`sandbox.py`, `gate.sandbox` is `sandbox_mode`, `gate.sandbox_network` is `network`)
    that hides the state folders, `tree` and the lead's repository (`lead`) and its git folder. Raises
    gitx.GitError."""
    if tree is None:
        return InPlace(tree, here)
    if how != "scratch":  # the merge worktree itself, linked to the lead's git folder, which its git needs
        return InPlace(tree, here, for_lead(sandbox_mode, lead or tree, network=network, keep=[tree], git=True))
    prefix = here.resolve().relative_to(tree.resolve()).as_posix() if here.resolve() != tree.resolve() else ""
    runner = ScratchTree(tree, prefix, keep)
    runner.sandbox = for_lead(sandbox_mode, lead or tree, network=network, also=[tree], keep=[runner.folder])
    return runner
