"""Mutation testing on the changed lines, with `its`'s own mutator.

    python -m its_quality.diffmut --base origin/main --include src/idea_to_scaffold --include tools/its_quality \\
        --exclude src/idea_to_scaffold/templates -- tests/unit tests/integration

For each Python line the branch added or changed, it makes the small wrong versions `idea_to_scaffold.mutation`
makes for the gate (a comparison flipped, an operator swapped, a number moved by one, a returned value dropped),
writes each one into a copy of the repository, runs the given tests there, and puts the file back. The working tree
itself is never written. `--jobs` copies run side by side (one per CPU by default). A mutant the tests still pass
on survived: the tests don't pin that line down. Each survivor must be killed with a better test, or the line
marked `# mutation: ok, <why the change can't matter>` so the reason sits in the diff for review.

Exit codes: 0 when every mutant is killed, 1 when one survives, 2 when it can't run (git fails, a mark has no
reason, a copy can't import the code it mutates, or the tests fail before any mutation).
"""
from __future__ import annotations

import argparse
import io
import os
import queue
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import tokenize
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from idea_to_scaffold.mutation import Mutant, python_mutants

from .diff import changed_lines, filter_paths

Verdict = Literal["passed", "failed", "timeout"]
_MARK = re.compile(r"#\s*mutation:\s*ok\b[\s,:;.\-—]*(.*)$")


@dataclass(frozen=True)
class Allowances:
    reasons: dict[int, str]  # line -> why a mutant there can't matter
    bare: list[int]          # lines marked with no reason


def allowances(text: str) -> Allowances:
    """The `# mutation: ok, <reason>` marks in the comments of `text` (never inside a string)."""
    reasons: dict[int, str] = {}
    bare: list[int] = []
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type != tokenize.COMMENT:
            continue
        mark = _MARK.search(tok.string)
        if mark is None:
            continue
        reason = mark.group(1).strip()
        if reason:
            reasons[tok.start[0]] = reason
        else:
            bare.append(tok.start[0])
    return Allowances(reasons, bare)


@dataclass
class Plan:
    mutants: list[Mutant] = field(default_factory=list)
    skipped: list[tuple[str, int, str]] = field(default_factory=list)  # (path, line, reason)
    errors: list[str] = field(default_factory=list)


def plan(changed: Mapping[str, set[int]], read: Callable[[str], str]) -> Plan:
    """The mutants of every changed line of every file in `changed`, less the lines marked as harmless."""
    out = Plan()
    for path in sorted(changed):
        text = read(path)
        try:
            marks = allowances(text)
            compile(text, path, "exec")
        except (tokenize.TokenError, SyntaxError, ValueError) as err:
            out.errors.append(f"{path}: can't be parsed: {err}")
            continue
        rows = set(changed[path])
        out.errors += [f"{path}:{row}: `# mutation: ok` needs a reason after it" for row in marks.bare if row in rows]
        out.skipped += [(path, row, why) for row, why in sorted(marks.reasons.items()) if row in rows]
        out.mutants += python_mutants(path, text, rows - set(marks.reasons))
    return out


@dataclass(frozen=True)
class Outcome:
    mutant: Mutant
    verdict: Verdict

    @property
    def survived(self) -> bool:
        return self.verdict == "passed"


def execute(mutants: Iterable[Mutant], *, originals: Mapping[str, str], write: Callable[[str, str], None],
            test: Callable[[], Verdict], progress: Callable[[int, int, Outcome], None] | None = None) -> list[Outcome]:
    """Write each mutant in turn, run `test`, and write the original back, even when `test` raises."""
    todo = list(mutants)
    out: list[Outcome] = []
    for i, mutant in enumerate(todo, start=1):
        write(mutant.path, mutant.text)
        try:
            outcome = Outcome(mutant, test())
        finally:
            write(mutant.path, originals[mutant.path])
        out.append(outcome)
        if progress is not None:
            progress(i, len(todo), outcome)
    return out


def render(made: Plan, outcomes: Sequence[Outcome]) -> str:
    """Survivors, skipped lines and the verdict, as plain text."""
    rows = [f"survived  {o.mutant.path}:{o.mutant.line}: {o.mutant.old} -> {o.mutant.new}"
            for o in outcomes if o.survived]
    rows += [f"          {path}:{line} skipped: {why}" for path, line, why in made.skipped]
    rows += [f"error     {e}" for e in made.errors]
    if not outcomes:
        rows.append(f"{'FAIL' if made.errors else 'PASS'}: no mutants on the changed lines")
        return "\n".join(rows)
    killed = sum(not o.survived for o in outcomes)
    verdict = "PASS" if killed == len(outcomes) and not made.errors else "FAIL"
    rows.append(f"{verdict}: {killed} of {len(outcomes)} killed")
    return "\n".join(rows)


@dataclass(frozen=True)
class Slot:
    """One place mutants can run: how to write a file there and how to run the tests there."""
    write: Callable[[str, str], None]
    test: Callable[[], Verdict]


def execute_parallel(mutants: Iterable[Mutant], *, originals: Mapping[str, str], slots: Sequence[Slot],
                     progress: Callable[[int, int, Outcome], None] | None = None) -> list[Outcome]:
    """`execute` spread over `slots`, one mutant per slot at a time. Outcomes come back in the mutants' order."""
    if not slots:
        raise ValueError("execute_parallel needs at least one slot")
    todo = list(mutants)
    free: queue.Queue[Slot] = queue.Queue()
    for slot in slots:
        free.put(slot)
    lock = threading.Lock()
    finished = 0

    def one(mutant: Mutant) -> Outcome:
        nonlocal finished
        slot = free.get()
        try:
            [outcome] = execute([mutant], originals=originals, write=slot.write, test=slot.test)
        finally:
            free.put(slot)
        with lock:
            finished += 1
            if progress is not None:
                progress(finished, len(todo), outcome)
        return outcome

    with ThreadPoolExecutor(max_workers=len(slots)) as pool:
        return list(pool.map(one, todo))


def import_roots(includes: Sequence[str], is_package: Callable[[str], bool]) -> tuple[list[str], list[str]]:
    """The folders to put on the import path so the mutated code is imported from the copy, and the packages to
    check that for: an included folder that is a package is imported from its parent, any other from itself."""
    roots: list[str] = []
    packages: list[str] = []
    for folder in includes:
        folder = folder.rstrip("/") or "."
        if is_package(folder):
            parent, _, name = folder.rpartition("/")
            root = parent or "."
            packages.append(name)
        else:
            root = folder
        if root not in roots:
            roots.append(root)
    return roots, packages


_SKIP_ANYWHERE = {".git", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis"}
_SKIP_AT_ROOT = {".venv", "venv", "build", "dist", "coverage.json"}


def copy_tree(repo: Path, dest: Path) -> None:
    """Copy the working tree of `repo` (uncommitted changes included) without git, caches or build output. Every
    copied file is writable by its owner, whatever it was in `repo`."""
    def ignore(folder: str, names: list[str]) -> set[str]:
        skip = {n for n in names if n in _SKIP_ANYWHERE or n.endswith(".egg-info")}
        if Path(folder) == repo:
            skip |= {n for n in names if n in _SKIP_AT_ROOT or n.startswith(".coverage")}
        return skip
    def copy_writable(src: str, dst: str) -> None:  # mutants are written into the copy, read-only or not
        shutil.copy2(src, dst)
        os.chmod(dst, os.stat(dst).st_mode | stat.S_IWUSR)
    shutil.copytree(repo, dest, ignore=ignore, symlinks=True, copy_function=copy_writable)


def _env(copy: Path, roots: Sequence[str]) -> dict[str, str]:
    paths = [str(copy / root) for root in roots]
    if os.environ.get("PYTHONPATH"):
        paths.append(os.environ["PYTHONPATH"])
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join(paths)}


def _runner(copy: Path, tests: Sequence[str], timeout: float, env: Mapping[str, str]) -> Callable[[], Verdict]:
    command = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *tests]

    def run() -> Verdict:
        try:
            done = subprocess.run(command, cwd=copy, env=dict(env), capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return "timeout"
        return "passed" if done.returncode == 0 else "failed"
    return run


def _import_problems(copy: Path, packages: Sequence[str], env: Mapping[str, str]) -> list[str]:
    """The packages that a test run in `copy` would not import from `copy`."""
    problems = []
    for name in packages:
        done = subprocess.run([sys.executable, "-c", f"import {name}; print({name}.__file__)"], cwd=copy,
                              env=dict(env), capture_output=True, encoding="utf-8")
        where = done.stdout.strip()
        if done.returncode != 0 or not Path(where).resolve().is_relative_to(copy.resolve()):
            problems.append(f"{name} is imported from {where or 'nowhere'}, not the copy: {done.stderr.strip()}")
    return problems


def default_jobs() -> int:
    """One copy per CPU."""
    return os.cpu_count() or 1


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, not {value}")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="diffmut", description="Mutation testing on the changed lines.")
    parser.add_argument("--base", default="origin/main", help="branch the change is measured against")
    parser.add_argument("--include", action="append", default=[], help="folder whose Python files are mutated")
    parser.add_argument("--exclude", action="append", default=[], help="folder left out")
    parser.add_argument("--repo", default=".", help="repository root")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds one test run may take")
    parser.add_argument("--jobs", type=_positive, default=default_jobs(), help="copies run side by side")
    parser.add_argument("tests", nargs="*", default=["tests/unit", "tests/integration"], help="what pytest runs")
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    try:
        changed = filter_paths(changed_lines(repo, args.base), args.include, args.exclude)
    except subprocess.CalledProcessError as err:
        print(f"diffmut: git failed: {(err.stderr or '').strip()}", file=sys.stderr)
        return 2
    changed = {p: lines for p, lines in changed.items() if lines}
    originals = {p: (repo / p).read_text(encoding="utf-8") for p in changed}
    made = plan(changed, originals.__getitem__)
    if made.errors or not made.mutants:
        print(render(made, []))
        return 2 if made.errors else 0
    roots, packages = import_roots(args.include, lambda f: (repo / f / "__init__.py").is_file())
    with tempfile.TemporaryDirectory(prefix="diffmut-") as tmp:
        copies = [Path(tmp) / f"copy{i}" for i in range(min(args.jobs, len(made.mutants)))]
        for copy in copies:
            copy_tree(repo, copy)
        first = copies[0]
        problems = _import_problems(first, packages, _env(first, roots))
        if problems:
            print("\n".join(f"diffmut: {p}" for p in problems), file=sys.stderr)
            return 2
        if _runner(first, args.tests, args.timeout, _env(first, roots))() != "passed":
            print("diffmut: the tests fail before any mutation; fix them first", file=sys.stderr)
            return 2

        def slot(copy: Path) -> Slot:
            def write(path: str, text: str) -> None:
                (copy / path).write_text(text, encoding="utf-8")
            return Slot(write, _runner(copy, args.tests, args.timeout, _env(copy, roots)))

        def progress(i: int, n: int, o: Outcome) -> None:
            print(f"[{i}/{n}] {'SURVIVED' if o.survived else o.verdict:8} {o.mutant.path}:{o.mutant.line} "
                  f"{o.mutant.old} -> {o.mutant.new}", flush=True)  # mutation: ok, flushing changes when, not what

        outcomes = execute_parallel(made.mutants, originals=originals, slots=[slot(c) for c in copies],
                                    progress=progress)
    print(render(made, outcomes))
    return 0 if all(not o.survived for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
