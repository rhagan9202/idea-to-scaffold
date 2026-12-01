"""Test strength: mutation testing on the lines a branch changed (`gate.mutation: warn`).

The gate checks that tests weren't weakened, that new ones fail on the parent and that they ran. None of that says
whether they would catch a wrong implementation: agents write tests that are valid but weak (TestSuiteBench: 74 to
96% valid, 19 to 56% of mutants caught). Red on parent is one mutant, the parent commit. This check makes more:

- it takes the lines the branch added or changed in the item's code (not its tests), on the merged result land and
  gate check;
- it makes small wrong versions of them, one at a time: a comparison flipped (`==` to `!=`, `<` to `>=`), an
  arithmetic or boolean operator swapped (`+` to `-`, `and` to `or`), a number moved by one, `True` for `False`, a
  returned value dropped (`return None`);
- it runs the item's Verify on each (when there is none: the test command, or in a package with components the
  `test` of the component the mutated file is in, in its folder), without the held-out tests, and counts the
  mutants that still pass: they are changes to the code the tests didn't notice.

A survivor gives a `weak_tests` note (warn-only, for one release) with the score and a few of the survivors. Some
survivors are equivalent mutants (they don't change what the code does); the note is for the lead or reviewer to
read, not a refusal. It is time-capped (`gate.mutation_timeout` seconds in all, 120 by default) and capped at
`MAX_MUTANTS` mutants, spread across the changed lines. Python files are mutated by token and must still compile;
JavaScript and TypeScript lines by operator, outside strings and comments. Other languages aren't mutated.

`its land` runs it when `gate.mutation` is `warn` (new scaffolds set it), and always on the winner of an adopted
item with two or more candidates, since choosing among candidates by their test results spends some of those
tests' independence. `its gate` runs it when `gate.mutation` is `warn`.
"""
from __future__ import annotations

import difflib
import io
import re
import time
import tokenize
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import claims as cl
from . import gate, gitx, tamper
from .checks import Check, Settings, run_check
from .package import Package
from .sandbox import Sandbox

MODES = ("off", "warn")
DEFAULT_TIMEOUT = 120.0
MAX_MUTANTS = 24
SHOWN = 5  # survivors named in the finding

PY_OPS = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">", "+": "-", "-": "+", "*": "/",
          "/": "*", "//": "*", "%": "*", "+=": "-=", "-=": "+=", "is": "is not", "in": "not in"}
PY_NAMES = {"True": "False", "False": "True", "and": "or", "or": "and"}
JS_OPS = {"===": "!==", "!==": "===", "==": "!=", "!=": "==", "<=": ">", ">=": "<", "<": ">=", ">": "<=",
          "&&": "||", "||": "&&", "+": "-", "-": "+", "*": "/", "/": "*", "true": "false", "false": "true"}
JS_OP_RE = re.compile(r"===|!==|==|!=|<=|>=|&&|\|\||\btrue\b|\bfalse\b"
                      r"|(?<![<>=!])<(?![<=])|(?<![-=<>])>(?![>=])"
                      r"|(?<![+\-*/=])[+\-*/](?![+\-*/=>])")
JS_RETURN_RE = re.compile(r"\breturn\s+(?!;)(.+?);?\s*$")


@dataclass(frozen=True)
class Mutant:
    path: str      # package-relative
    line: int      # 1-based
    old: str       # the code it changed
    new: str       # what it changed it to
    text: str      # the whole mutated file

    def to_dict(self) -> dict:
        return {"file": self.path, "line": self.line, "from": self.old, "to": self.new}


def changed_lines(before: str | None, after: str) -> set[int]:
    """The 1-based lines of `after` that the branch added or changed."""
    old, new = (before or "").splitlines(), after.splitlines()
    out: set[int] = set()
    for tag, _, _, j1, j2 in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            out.update(range(j1 + 1, j2 + 1))
    return out


def _swap(text: str, row: int, start: int, end: int, new: str) -> str:
    lines = text.splitlines(keepends=True)
    line = lines[row - 1]
    lines[row - 1] = line[:start] + new + line[end:]
    return "".join(lines)


def python_mutants(path: str, text: str, rows: set[int]) -> list[Mutant]:
    """Mutants of the Python file `text` on `rows`, each one that still compiles."""
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return []
    out: list[Mutant] = []
    for i, tok in enumerate(tokens):
        row = tok.start[0]
        if row not in rows or tok.start[0] != tok.end[0]:
            continue
        old, new, end = tok.string, None, tok.end[1]
        if tok.type == tokenize.OP and old in PY_OPS:
            new = PY_OPS[old]
        elif tok.type == tokenize.NAME and old in PY_NAMES:
            new = PY_NAMES[old]
        elif tok.type == tokenize.NAME and old in ("is", "in"):
            new = PY_OPS[old]
        elif tok.type == tokenize.NUMBER and old.isdigit():
            new = str(int(old) + 1)
        elif tok.type == tokenize.NAME and old == "return":
            rest = [t for t in tokens[i + 1:] if t.type not in (tokenize.COMMENT,)]
            stop = next((t for t in rest if t.type in (tokenize.NEWLINE, tokenize.ENDMARKER)), None)
            if stop is None or stop.start[0] != row or rest[0] is stop:
                continue
            value = text.splitlines()[row - 1][tok.end[1]:stop.start[1]].strip()
            if value == "None" or not value:
                continue
            old, new, end = f"return {value}", "return None", stop.start[1]
        if new is None:
            continue
        mutated = _swap(text, row, tok.start[1], end, new)
        try:
            compile(mutated, path, "exec")
        except (SyntaxError, ValueError):
            continue
        out.append(Mutant(path, row, old, new, mutated))
    return out


def _mask(line: str) -> str:
    """`line` with its string literals and comment blanked out, so operators are found only in code."""
    out, quote, i = [], None, 0
    while i < len(line):
        ch = line[i]
        if quote:
            out.append(" ")
            if ch == "\\":
                out.append(" ")
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
            out.append(" ")
        elif line.startswith("//", i):
            out.append(" " * (len(line) - i))
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out)[:len(line)]


def js_mutants(path: str, text: str, rows: set[int]) -> list[Mutant]:
    """Mutants of the JavaScript or TypeScript file `text` on `rows`, by operator outside strings and comments."""
    lines = text.splitlines(keepends=True)
    out: list[Mutant] = []
    for row in sorted(rows):
        if row > len(lines):
            continue
        line = lines[row - 1]
        if row == 1 and line.startswith("#!"):
            continue  # a hashbang (`#!/usr/bin/env node`): node skips it, so a change there changes nothing
        code = _mask(line.rstrip("\n"))
        if code.lstrip().startswith(("import ", "export {", "*", "/*")):
            continue
        for m in JS_OP_RE.finditer(code):
            new = JS_OPS[m.group(0)]
            out.append(Mutant(path, row, m.group(0), new, _swap(text, row, m.start(), m.end(), new)))
        ret = JS_RETURN_RE.search(code)
        if ret and ret.group(1).strip() not in ("undefined", "null"):
            value = line[ret.start(1):ret.end(1)]
            out.append(Mutant(path, row, f"return {value.strip()}", "return undefined",
                              _swap(text, row, ret.start(1), ret.end(1), "undefined")))
    return out


def mutants_for(pkg: Package, inspection: gate.Inspection, here: Path) -> list[Mutant]:
    """The mutants of the lines the branch changed in the item's code, in the tree `here`, spread across files and
    lines up to MAX_MUTANTS."""
    globs = inspection.policy.test_paths or []
    per_file: list[list[Mutant]] = []
    for change in inspection.changes:
        path = change.path
        if change.status == "D" or path.startswith("../") or not tamper.is_code(path) \
                or gate.is_test_path(pkg, path, globs) or tamper.is_test_config(path) \
                or (inspection.touches and not gate.covered(path, inspection.touches)):
            continue
        try:
            text = (here / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rows = changed_lines(_base_text(pkg, inspection, change), text)
        made = python_mutants(path, text, rows) if path.endswith(".py") else js_mutants(path, text, rows)
        if made:
            per_file.append(made)
    order = [made[i] for i in range(max(map(len, per_file), default=0)) for made in per_file if i < len(made)]
    if len(order) > MAX_MUTANTS:  # an even spread over files and lines
        step = len(order) / MAX_MUTANTS
        order = [order[int(k * step)] for k in range(MAX_MUTANTS)]
    return order


def _base_text(pkg: Package, inspection: gate.Inspection, change: gate.Change) -> str | None:
    """The file as the integration branch has it, so the merged result's other lines (what landed since the branch
    forked) aren't counted as the branch's; else as it was at the fork point."""
    ref = inspection.base or inspection.merge_base
    if not ref:
        return None
    data = gitx.show(cl.toplevel(pkg.root), f"{ref}:{change.git_path or change.path}")
    return data.decode("utf-8", "replace") if data is not None else None


def _clear_bytecode(path: Path) -> None:
    """Remove the compiled copies of `path`, so the next run reads the source as it is now: a mutant of the same
    size, written within the same second, would otherwise run the original's bytecode."""
    for compiled in (path.parent / "__pycache__").glob(f"{path.stem}.*.pyc"):
        compiled.unlink(missing_ok=True)


def check(pkg: Package, inspection: gate.Inspection, here: Path, verify: Check | Callable[[str], Check | None],
          settings: Settings, *, timeout: float = DEFAULT_TIMEOUT, ignore: list[str] = (),
          sandbox: Sandbox | None = None, hide: list[Path] = ()) -> dict | None:
    """Run `verify` in the tree `here` once for each mutant of the changed lines, within `timeout` seconds in
    all, leaving out the `ignore` paths (the held-out tests). `verify` is one check for every mutant, or a function
    that gives the check for a mutated file (a component's `test`, run in its folder), None for a file no command
    tests: those aren't mutated, and the result names them (`not_run`). Returns the result, or None with no mutant
    to try."""
    made = [(mutant, verify(mutant.path) if callable(verify) else verify) for mutant in mutants_for(pkg, inspection, here)]
    mutants = [(mutant, by) for mutant, by in made if by is not None]
    left_out = list(dict.fromkeys(mutant.path for mutant, by in made if by is None))
    if not mutants:
        return None
    started = time.monotonic()
    killed: list[Mutant] = []
    survived: list[Mutant] = []
    for mutant, by in mutants:
        left = timeout - (time.monotonic() - started)
        if left <= 1:
            break
        target = here / mutant.path
        original = target.read_bytes()  # put back byte for byte: a text write on Windows would turn \n into \r\n
        try:
            target.write_text(mutant.text, encoding="utf-8", newline="")
            _clear_bytecode(target)
            result = run_check(by, here / by.folder if by.folder else here,
                               Settings(settings.env, min(settings.timeout, left)), ignore=list(ignore),
                               sandbox=sandbox, hide=list(hide))
        finally:
            target.write_bytes(original)
            _clear_bytecode(target)
        (survived if result["passed"] else killed).append(mutant)
    ran = len(killed) + len(survived)
    out = {"command": ", ".join(dict.fromkeys(by.command for _, by in mutants)), "mutants": len(mutants), "ran": ran,
           "killed": len(killed), "survived": len(survived), "score": round(len(killed) / ran, 2) if ran else None,
           "survivors": [m.to_dict() for m in survived[:SHOWN]], "timed_out": ran < len(mutants)}
    if left_out:
        out["not_run"] = left_out
    return out


def finding(result: dict | None) -> dict | None:
    """The `weak_tests` note for a result with survivors, or None."""
    if not result or not result["survived"]:
        return None
    shown = "; ".join(f"{s['file']}:{s['line']} `{s['from']}` to `{s['to']}`" for s in result["survivors"])
    cut = f" (it ran {result['ran']} of {result['mutants']} in the time allowed)" if result["timed_out"] else ""
    return {"kind": "weak_tests", "score": result["score"], "survived": result["survived"], "ran": result["ran"],
            "survivors": result["survivors"],
            "message": f"{result['survived']} of {result['ran']} small changes to the lines the branch changed "
                       f"still pass {result['command']}{cut}: {shown}. Tests that fail on these would show the code "
                       "does what the item asks; some may change nothing the item cares about"}
