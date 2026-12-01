"""Coverage of the changed lines: statements and branches, from a coverage.py JSON report.

    python -m its_quality.diffcov --report coverage.json --base origin/main --fail-under 95 \\
        --include src/idea_to_scaffold --include tools/its_quality --exclude src/idea_to_scaffold/templates

A changed line counts when it is a statement (run or not). A branch counts when it starts on a changed line. The
score is coverage.py's own formula over those: (statements run + branches taken) / (statements + branches). A
changed file under the included folders that the report doesn't hold fails the check: nothing measured it.
Exit codes: 0 at or above the floor, 1 below it, 2 when the report can't be read.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .diff import changed_lines, filter_paths


@dataclass(frozen=True)
class FileScore:
    path: str
    statements: int
    covered_statements: int
    branches: int
    covered_branches: int
    missing_lines: tuple[int, ...]
    missing_branches: tuple[tuple[int, int], ...]

    @property
    def total(self) -> int:
        return self.statements + self.branches

    @property
    def covered(self) -> int:
        return self.covered_statements + self.covered_branches

    @property
    def percent(self) -> float:
        return 100.0 if self.total == 0 else 100.0 * self.covered / self.total


@dataclass
class Result:
    files: list[FileScore] = field(default_factory=list)
    unmeasured: list[str] = field(default_factory=list)

    @property
    def percent(self) -> float:
        total = sum(f.total for f in self.files)
        return 100.0 if total == 0 else 100.0 * sum(f.covered for f in self.files) / total

    def passed(self, floor: float) -> bool:
        return not self.unmeasured and self.percent >= floor


def _arcs(entries: Any) -> list[tuple[int, int]]:
    return [(int(a), int(b)) for a, b in entries or []]


def score_file(path: str, report: Mapping[str, Any], lines: set[int]) -> FileScore:
    """Score one file's entry of a coverage JSON report on `lines`."""
    executed = set(report.get("executed_lines") or [])
    missing = set(report.get("missing_lines") or [])
    hit = [a for a in _arcs(report.get("executed_branches")) if a[0] in lines]
    missed = [a for a in _arcs(report.get("missing_branches")) if a[0] in lines]
    return FileScore(path=path,
                     statements=len((executed | missing) & lines),
                     covered_statements=len(executed & lines),
                     branches=len(hit) + len(missed),
                     covered_branches=len(hit),
                     missing_lines=tuple(sorted(missing & lines)),
                     missing_branches=tuple(sorted(missed)))


def evaluate(report: Mapping[str, Any], changed: Mapping[str, set[int]]) -> Result:
    """Score every changed file against a coverage JSON report (`{"files": {path: entry}}`)."""
    files = {str(path).replace("\\", "/"): entry for path, entry in (report.get("files") or {}).items()}
    result = Result()
    for path in sorted(changed):
        lines = changed[path]
        if not lines:
            continue
        if path not in files:
            result.unmeasured.append(path)
            continue
        result.files.append(score_file(path, files[path], lines))
    return result


def _ranges(numbers: Sequence[int]) -> str:
    """`[2, 3, 4, 7]` as `2-4, 7`."""
    spans: list[list[int]] = []
    for n in numbers:
        if spans and spans[-1][1] == n - 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def render(result: Result, floor: float) -> str:
    """A plain-text report: each changed file's score and what it is missing, then the verdict."""
    rows = []
    for f in result.files:
        row = f"{f.percent:6.1f}%  {f.path}  ({f.covered}/{f.total})"
        if f.missing_lines:
            row += f"\n          lines {_ranges(f.missing_lines)} never ran"
        if f.missing_branches:
            arcs = ", ".join(f"{a}->{'exit' if b < 0 else b}"  # mutation: ok, no arc ends at line 0, so < 1 is the same
                             for a, b in f.missing_branches)
            row += f"\n          branches {arcs} never taken"
        rows.append(row)
    rows += [f"   ---   {path}  not in the coverage report: no test imported it" for path in result.unmeasured]
    verdict = "PASS" if result.passed(floor) else "FAIL"
    rows.append(f"{verdict}: {result.percent:.1f}% of changed statements and branches covered (floor {floor:g}%)")
    return "\n".join(rows)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="diffcov", description="Coverage of the changed lines.")
    parser.add_argument("--report", default="coverage.json", help="coverage.py JSON report")
    parser.add_argument("--base", default="origin/main", help="branch the change is measured against")
    parser.add_argument("--fail-under", type=float, default=95.0, help="floor, in percent")
    parser.add_argument("--include", action="append", default=[], help="folder whose Python files are measured")
    parser.add_argument("--exclude", action="append", default=[], help="folder left out")
    parser.add_argument("--repo", default=".", help="repository root")
    args = parser.parse_args(argv)
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        print(f"diffcov: can't read {args.report}: {err}", file=sys.stderr)
        return 2
    try:
        changed = filter_paths(changed_lines(Path(args.repo), args.base), args.include, args.exclude)
    except subprocess.CalledProcessError as err:
        print(f"diffcov: git failed: {(err.stderr or '').strip()}", file=sys.stderr)
        return 2
    result = evaluate(report, changed)
    print(render(result, args.fail_under))
    return 0 if result.passed(args.fail_under) else 1


if __name__ == "__main__":
    sys.exit(main())
