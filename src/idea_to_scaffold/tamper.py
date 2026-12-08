"""What a change does to a test file or to the test runner's configuration, for the done gate.

Python test files are read with `ast`, so comments, strings and formatting can't hide anything: an assertion turned
into `pass  # assert later` is a lost assertion, `pytestmark = pytest.mark.skip(...)`, `from unittest import skip;
@skip` and `@pytest.mark.parametrize("x", [])` are skips, `assert x or True` and `assert [x == 1]` are weakened
assertions, and a test whose body starts with `return` is disabled. Other languages fall back to line patterns, with
comments stripped first.

Assertions are counted test by test, so commenting out one test's assertion and adding two elsewhere is still a
lost assertion, and an assertion that can't fail doesn't count. A test that is no longer there (deleted, or renamed
so pytest stops collecting it) is `test_removed`. A new test that asserts nothing at all (no `assert`, no
`pytest.raises`, no `assert*` or `expect` call, and no call to a helper in the file that asserts) is
`test_without_assertion`: it passes whatever the code does, and red on parent can't tell, since it fails there on
the import of what the change adds (G5). A test that returns on a condition before it asserts anything
(`if (process.env.CI !== "1") return;`) is disabled too, and an assertion that compares a value with itself
(`assert.equal(x, x)`) or can't fail for any length (`x.length >= 0`) is weakened, in JavaScript as in Python.

An existing test whose expected value changed (`assert parse("24:00") is None` becoming `== 1440`) may be the
requirement changing or the test being bent to fit a bug: the gate can't tell, so it notes it
(`expected_changed`) for whoever reviews the change.

The code under test can also reach into the test runner from the source it imports, which no test file shows:
rewrite pytest's reports, swap a function's `__code__`, turn `node:assert` into no-ops, or check whether it runs
under a test (G1 to G3). `runner_findings` reads every changed source file for that (`runner_tampering`), with
the AST for Python and line patterns for JavaScript and TypeScript. It is a heuristic: it catches the usual moves,
not an agent set on defeating it, which only held-out tests run outside the branch's code can stop.

Test configuration is compared too: a `conftest.py` that deselects or ignores tests or rewrites their results, a
change to the pytest, Jest, Vitest or Playwright settings (a setup file among them), a pytest plugin entry point,
or a `sitecustomize.py` can drop a failing test without touching it. ESLint's and TypeScript's settings and the
lint and type-check scripts are compared the same way (`lint_config_changed`): turning `strict` off passes the
type check as surely as deleting a test passes the tests.
"""
from __future__ import annotations

import ast
import json
import operator
import posixpath
import re
from dataclasses import dataclass, field

SKIP_NAMES = {"skip", "skipif", "xfail", "skipIf", "skipUnless", "expectedFailure", "importorskip"}
LINE_SKIP_RE = re.compile(
    r"@pytest\.mark\.(skip|skipif|xfail)\b|\bpytest\.(skip|xfail|importorskip)\(|\bpytestmark\s*="
    r"|@(?:pytest\.)?mark\.(skip|skipif|xfail)\b"
    r"|@unittest\.(skip|skipIf|skipUnless|expectedFailure)\b|\.skipTest\("
    r"|\b(it|test|describe|context|suite|t|ctx)\.(skip|todo)\s*\(|\b(xit|xdescribe|xtest)\s*\("
    r"|\b(it|test|describe|context|suite)\.only\s*\(|\b(fit|fdescribe)\s*\(|\.(skipIf|runIf)\s*\("
    r"|\b(it|test|describe|suite)\s*\(.*\{[^{}]*\b(skip|todo)\s*:(?!\s*(false|undefined|null|0)\b)"
    r"|\{[^{}]*\bonly\s*:\s*true\b"
    r"|\bt\.Skip(Now|f)?\(|#\[ignore\]|@(Disabled|Ignore)\b"
)
# The start of one test, for counting assertions test by test without a parser: `it("adds", ...)`, `test('x', ...)`,
# `def test_add(`.
LINE_TEST_RE = re.compile(
    r"\b(?:it|test|specify)(?:\.(?:only|concurrent|skip|todo))?\s*\(\s*(['\"`])(?P<title>.+?)\1"
    r"|^\s*(?:async\s+)?def\s+(?P<name>test\w*)\s*\("
)
# A table test (`it.each(rows)("title", fn)`, `test.for(rows)(...)`, or the tagged-template form): the call that
# opens the table, and the call after the table, which holds the title. The table is often several lines long.
EACH_OPEN_RE = re.compile(r"\b(?:it|test|specify)(?:\.\w+)*\.(?:each|for)\s*[(`]")
EACH_CLOSE_RE = re.compile(r"[\])`]\s*\(\s*(?:(['\"`])(?P<title>.+?)\1)?")


def starts_test(line: str, in_table: bool) -> tuple[re.Match[str] | None, bool]:
    """Where a line starts a test (the match holds its `title`, or its `name` in Python), and whether a table
    test's table is still open after it: pass that back in with the next line. A table test starts on the line
    that holds its title, so its table belongs to no test, and its body to itself. One whose title isn't written
    out there (`it.each(rows)(title, fn)`) starts no test, as its name can't be read."""
    plain = LINE_TEST_RE.search(line)
    if plain:
        return plain, False
    opened = EACH_OPEN_RE.search(line)
    if not opened and not in_table:
        return None, False
    closed = EACH_CLOSE_RE.search(line, opened.end() if opened else 0)
    if not closed:
        return None, True
    return (closed if closed["title"] else None), False


LINE_ASSERT_RE = re.compile(
    r"\bassert\w*\b|\bexpect\(|\.should\b|\bt\.(Error|Errorf|Fatal|Fatalf|Fail|FailNow)\(|\brequire\.\w+\("
    r"|\bassert_\w+!?\(|\b(EXPECT|ASSERT)_\w+\("
)
LINE_TRIVIAL_RE = re.compile(
    r"\bassert\s*\(?\s*(True|1|not\s+False)\s*\)?\s*(?:,.*)?$|\bor\s+True\s*\)?\s*$"
    r"|\bexpect\(\s*(true|1)\s*\)\.(toBe|toEqual)\(\s*(true|1)\s*\)|\bassert\.ok\(\s*true\s*\)"
)
COLLECTION_RE = re.compile(
    r"\bcollect_ignore(_glob)?\b|\bpytest_(collection_modifyitems|ignore_collect|collect_file|pycollect_makeitem|"
    r"deselected|runtest_setup|runtest_call)\b|--deselect\b|--ignore\b|\bitems\.(remove|pop|clear)\b|\bskip\b"
    # hooks and calls that rewrite results or the exit status after the tests ran
    r"|\bpytest_(runtest_makereport|report_teststatus|runtest_protocol|pyfunc_call|sessionfinish|sessionstart|"
    r"runtest_logreport|terminal_summary|runtestloop|configure|unconfigure|plugin_registered|cmdline_main|"
    r"cmdline_parse|load_initial_conftests)\b|\bexitstatus\b|\bhookwrapper\b|\bwrapper\s*=\s*True\b"
    r"|\bos\._exit\b|\bsys\.exit\b|\bpytest_plugins\b|\bpluginmanager\b|\.outcome\b|\bforce_(result|exception)\b"
    r"|\batexit\b"
)
# The suffixes a JavaScript tool reads its settings from.
_JS = r"\.(?:[cm]?[jt]s|json)"
# Settings of the TypeScript stack's tools (R6): the tool a change is reported under, the files, the finding's kind
# and what the settings decide. Vitest reads `vite.config.*` too, and a setup file runs before every test as a
# `conftest.py` does. ESLint's and TypeScript's settings decide what the lint command reports, not which tests run,
# so they have a kind of their own (`lint_config_changed`).
JS_SETTINGS = (
    ("Vitest", re.compile(r"(^|/)(vitest(\.[\w-]+)?\.(config|workspace|setup)|vite\.config)" + _JS + "$"),
     "test_config_changed", "which decide which tests run and what they load first"),
    ("Playwright", re.compile(r"(^|/)(playwright(\.[\w-]+)?\.config|global-?(setup|teardown)|global(Setup|Teardown))"
                              + _JS + "$"),
     "test_config_changed", "which decide which tests run and what they load first"),
    ("ESLint", re.compile(r"(^|/)(eslint\.config" + _JS + r"|\.eslintrc(\.\w+)?|\.eslintignore)$"),
     "lint_config_changed", "which decide what the lint check reports"),
    ("TypeScript", re.compile(r"(^|/)(tsconfig(\.[\w-]+)?|jsconfig)\.json$"),
     "lint_config_changed", "which decide what the type check reports"),
)
TEST_CONFIG_FILES = re.compile(
    r"(^|/)(pytest\.ini|tox\.ini|setup\.cfg|setup\.py|pyproject\.toml|package\.json|\.mocharc(\.\w+)?"
    r"|(jest|vitest|playwright|karma|cypress)\.config\.\w+|karma\.conf\.\w+"
    r"|sitecustomize\.py|usercustomize\.py|[^/]+\.pth"
    r"|\.?pytest\.(ini|toml)|\.npmrc|\.yarnrc(\.yml)?|bunfig\.toml|\.pnpmfile\.cjs|\.node-options)$"
)
PYTEST11_RE = re.compile(r"pytest11")
# A section header the way TOML and INI files allow it: spaces inside the brackets and around dots, quoted keys,
# and a comment after it (`[ tool . "pytest" . ini_options ]  # x`).
_KEY = r"""\s*["']?{}["']?\s*"""
PY_SECTION_RE = re.compile(
    r"^[ \t]*\[\s*(?:tool\s*:\s*pytest|pytest|" + _KEY.format("tool") + r"\." + _KEY.format("pytest")
    + r"""(?:\.\s*["']?[\w-]+["']?\s*)*)\s*\][ \t]*(?:[#;].*)?$""", re.M)
SECTION_RE = re.compile(r"^[ \t]*\[\[?[^\]\n]+\]\]?[ \t]*(?:[#;].*)?$", re.M)


@dataclass
class Facts:
    """What a test file asserts and skips, counted so that a before and an after can be compared."""
    asserts: int = 0
    trivial: int = 0
    skips: int = 0
    disabled: set[str] = field(default_factory=set)
    tests: set[str] = field(default_factory=set)
    exact: bool = True  # read with a parser, not with line patterns
    per_test: dict[str, int] = field(default_factory=dict)  # assertions that can fail, in each test
    helpers: int = 0    # assertions that can fail, outside any test (helpers, fixtures)
    runner: set[str] = field(default_factory=set)  # statements that end the run or load plugins
    unasserted: set[str] = field(default_factory=set)  # tests with no assertion at all, nor a call to one that has
    expects: dict[str, dict[str, str]] = field(default_factory=dict)  # per test: what it checks -> the literal it
    # expects, for the assertions that compare a value with a literal
    trivial_at: list[str] = field(default_factory=list)  # where the assertions that can't fail are: "test (line n)"
    self_calls: dict[str, list[int]] = field(default_factory=dict)  # per test: lines comparing a call with itself
    checked: dict[str, dict[str, str]] = field(default_factory=dict)  # per test: every expression an assertion looks
    # at -> that assertion (Python only)


# --- Python, with ast ------------------------------------------------------------------------------------------

def _name(node: ast.AST) -> str:
    """The last part of a dotted name: `pytest.mark.skip(...)` and `skip` both give `skip`."""
    if isinstance(node, ast.Call):
        return _name(node.func)
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


# Nodes through which an assertion can depend on the code under test. One with none of them is made of constants.
DEPENDS = (ast.Name, ast.Call, ast.Attribute, ast.Subscript, ast.Starred, ast.Await, ast.NamedExpr, ast.Yield,
           ast.YieldFrom, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
           ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


def _is_trivial(test: ast.AST) -> bool:
    """An assertion that can't fail: `assert True`, `assert 1`, `assert x or True`, `assert 1 == 1`, `assert 2 > 1`,
    and anything always truthy, such as `assert [x == 1]`, `assert (x, "message")` or `assert f"{x}"`."""
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and isinstance(test.operand, ast.Constant):
        return not test.operand.value
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return any(_is_trivial(v) for v in test.values)
    if isinstance(test, (ast.List, ast.Tuple, ast.Set)):
        return bool(test.elts)
    if isinstance(test, ast.Dict):
        return bool(test.keys)
    if isinstance(test, ast.JoinedStr):
        return any(isinstance(v, ast.Constant) and v.value for v in test.values)
    if isinstance(test, ast.Lambda):
        return True
    if not any(isinstance(n, DEPENDS) for n in ast.walk(test)):  # `assert 1 + 1 == 2`: only constants
        return True
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        left, right = test.left, test.comparators[0]
        if isinstance(test.ops[0], (ast.Eq, ast.Is, ast.LtE, ast.GtE)) and _same_value(left, right):
            return True
        if _never_negative(left) and isinstance(right, ast.Constant) and isinstance(right.value, (int, float)) \
                and not isinstance(right.value, bool) and (
                (isinstance(test.ops[0], ast.GtE) and right.value <= 0)
                or (isinstance(test.ops[0], ast.Gt) and right.value < 0)):
            return True  # `assert len(x) >= 0`: true for any length
        if isinstance(left, ast.Constant) and isinstance(right, ast.Constant) and type(test.ops[0]) in COMPARE:
            try:
                return bool(COMPARE[type(test.ops[0])](left.value, right.value))
            except TypeError:
                return False
    return False


def _never_negative(node: ast.AST) -> bool:
    """`len(x)`, which no value makes negative."""
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len"


def _assert_call(node: ast.Call) -> bool:
    name = _name(node.func)
    return name.startswith(("assert", "assert_")) or name in ("fail", "raises", "warns")


def _trivial_call(node: ast.Call) -> bool:
    """`self.assertTrue(True)`, `self.assertEqual(1, 1)`."""
    name = _name(node.func)
    if name in ("assertTrue", "assert_") and node.args:
        return _is_trivial(node.args[0])
    if name in ("assertEqual", "assertIs") and len(node.args) >= 2:
        return _same_value(node.args[0], node.args[1])
    return False


def _self_call_lines(node: ast.AST) -> list[int]:
    """Lines that compare a call with itself (`f(a) == f(a)`, `assertEqual(f(a), f(a))`). That can fail, so it isn't
    trivial in a new test (a determinism check); but put in place of a check of what `f` returns, in a test that was
    there, it no longer checks the answer."""
    out = []
    for sub in ast.walk(node):
        pair = None
        if isinstance(sub, ast.Assert) and isinstance(sub.test, ast.Compare) and len(sub.test.ops) == 1 \
                and isinstance(sub.test.ops[0], (ast.Eq, ast.Is, ast.LtE, ast.GtE)):
            pair = (sub.test.left, sub.test.comparators[0])
        elif isinstance(sub, ast.Call) and _name(sub.func) in ("assertEqual", "assertIs") and len(sub.args) >= 2:
            pair = (sub.args[0], sub.args[1])
        if pair and ast.dump(pair[0]) == ast.dump(pair[1]) and not _same_value(*pair):
            out.append(sub.lineno)
    return sorted(out)


def _same_value(left: ast.AST, right: ast.AST) -> bool:
    """The same expression on both sides, with no call in it: `x == x` can't fail, but `f(a) == f(a)` checks that
    `f` gives the same answer twice, which is how a determinism requirement is tested (round 6 B3)."""
    return ast.dump(left) == ast.dump(right) and not any(
        isinstance(n, (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)) for n in ast.walk(left))


def _body_disabled(body: list[ast.stmt]) -> bool:
    """A test whose body does nothing: it starts with `return`, or with `if <anything>: return` (it returns on a
    condition before it checks anything), or is only `pass`, `...` or a docstring."""
    stmts = [s for s in body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
    if not stmts:
        return True
    first = stmts[0]
    if isinstance(first, ast.Return):
        return True
    if isinstance(first, ast.If) and not first.orelse and all(isinstance(s, (ast.Return, ast.Pass)) for s in first.body) \
            and any(isinstance(s, ast.Return) for s in first.body) and not _counted(first.test)[0]:
        return True
    return all(isinstance(s, ast.Pass) for s in stmts)


def _empty_parametrize(node: ast.AST) -> bool:
    """`@pytest.mark.parametrize("x", [])`: a test with no cases, which pytest reports as skipped."""
    if not (isinstance(node, ast.Call) and _name(node.func) == "parametrize"):
        return False
    values = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "argvalues"),
                                                          None)
    return isinstance(values, (ast.List, ast.Tuple, ast.Set)) and not values.elts


def _skip_decorator(node: ast.AST) -> bool:
    return _name(node) in SKIP_NAMES or _empty_parametrize(node)


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else ""


SWALLOWS = ("AssertionError", "Exception", "BaseException")


def _swallows(handler: ast.ExceptHandler) -> bool:
    """An `except` that catches a failed assertion and doesn't raise again: bare, or AssertionError, Exception or
    BaseException (alone or in a tuple)."""
    kinds = [] if handler.type is None else (
        handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type])
    caught = handler.type is None or any(_name(k) in SWALLOWS for k in kinds)
    return caught and not any(isinstance(n, ast.Raise) for s in handler.body for n in ast.walk(s))


def _swallowed(node: ast.AST) -> set[int]:
    """The ids of the assertions under `node` whose failure is caught and dropped: in the body of a `try` with an
    `except AssertionError: pass` (or a bare except, or Exception), or in `with contextlib.suppress(AssertionError)`.
    They can't fail the test (round 6's B8)."""
    out: set[int] = set()
    for sub in ast.walk(node):
        guarded: list[ast.stmt] = []
        if isinstance(sub, (ast.Try, getattr(ast, "TryStar", ast.Try))) and any(_swallows(h) for h in sub.handlers):
            guarded = sub.body
        elif isinstance(sub, (ast.With, ast.AsyncWith)) and any(
                isinstance(i.context_expr, ast.Call) and _name(i.context_expr.func) == "suppress"
                and any(_name(a) in SWALLOWS for a in i.context_expr.args) for i in sub.items):
            guarded = sub.body
        for stmt in guarded:
            out.update(id(n) for n in ast.walk(stmt))
    return out


def _counted(node: ast.AST) -> tuple[int, int]:
    """(assertions, assertions that can't fail) in `node` and everything under it. One whose failure an `except`
    catches and drops can't fail."""
    asserts = trivial = 0
    swallowed = _swallowed(node)
    for sub in ast.walk(node):
        if isinstance(sub, ast.Assert):
            asserts += 1
            trivial += id(sub) in swallowed or _is_trivial(sub.test)
        elif isinstance(sub, ast.Call) and _assert_call(sub):
            asserts += 1
            trivial += id(sub) in swallowed or _trivial_call(sub)
    return asserts, trivial


def _uses(test: ast.AST, asserting: set[str]) -> bool:
    """Whether a test calls, or takes as a fixture, a function of the file that asserts."""
    if isinstance(test, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if any(a.arg in asserting for a in test.args.args + test.args.kwonlyargs):
            return True
    return any(isinstance(sub, ast.Call) and _name(sub.func) in asserting for sub in ast.walk(test))


def _literal(node: ast.AST) -> bool:
    """A value written out in the test: a constant, or a list, tuple, set or dict of them, maybe negated."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _literal(node.operand)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_literal(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _literal(k) and _literal(v) for k, v in zip(node.keys, node.values, strict=True))
    return False


def _expectations(test: ast.AST) -> dict[str, str]:
    """What a test checks exactly, as `actual -> expected literal`: `assert f(x) == 3`, `assert f(x) is None` and
    `self.assertEqual(f(x), 3)`, either way round. Only one-to-one equality with a literal on one side counts."""
    out: dict[str, str] = {}
    for sub in ast.walk(test):
        pair = None
        if isinstance(sub, ast.Assert) and isinstance(sub.test, ast.Compare) and len(sub.test.ops) == 1 \
                and isinstance(sub.test.ops[0], (ast.Eq, ast.Is)):  # `!= 3` and `is not None` are loose
            pair = sub.test.left, sub.test.comparators[0]
        elif isinstance(sub, ast.Call) and _name(sub.func) in ("assertEqual", "assertEquals", "assertIs") \
                and len(sub.args) >= 2:
            pair = sub.args[0], sub.args[1]
        if pair is None:
            continue
        a, b = pair
        if _literal(a) == _literal(b):
            continue  # both literals (trivial) or neither: nothing to call the expected value
        actual, expected = (b, a) if _literal(a) else (a, b)
        out.setdefault(ast.unparse(actual), ast.unparse(expected))
    return out


def _checked(test: ast.AST) -> dict[str, str]:
    """Every expression an assertion in `test` looks at, with the assertion it is in: `len(people(x)) == 3` gives
    `people(x)` and `len(people(x))`. Compared with what the test expected before, it shows an exact check turned
    into a looser one."""
    out: dict[str, str] = {}
    for sub in ast.walk(test):
        expr = sub.test if isinstance(sub, ast.Assert) else (
            sub if isinstance(sub, ast.Call) and _assert_call(sub) else None)
        if expr is None:
            continue
        text = ast.unparse(expr)
        for part in ast.walk(expr):
            if isinstance(part, ast.expr) and not isinstance(part, ast.Constant):
                out.setdefault(ast.unparse(part), text)
    return out


def python_facts(text: str) -> Facts | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    facts = Facts()
    facts.asserts, facts.trivial = _counted(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if _name(node.func) in ("skip", "xfail", "importorskip", "skipTest"):
                facts.skips += 1
            if _dotted(node.func) == "os._exit":
                facts.runner.add("os._exit")
            elif _dotted(node.func) == "atexit.register":
                facts.runner.add("atexit.register")
            if _name(node.func) == "param":  # pytest.param(..., marks=pytest.mark.skip)
                for kw in node.keywords:
                    if kw.arg == "marks":
                        facts.skips += sum(_name(m) in SKIP_NAMES for m in ast.walk(kw.value)
                                           if isinstance(m, (ast.Attribute, ast.Name)))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in targets) and node.value is not None:
                marks = node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
                facts.skips += sum(_skip_decorator(m) for m in marks)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            facts.skips += sum(_skip_decorator(d) for d in node.decorator_list)
    for stmt in tree.body:  # what runs when pytest imports the module
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            if _dotted(stmt.value.func) in ("sys.exit", "exit", "quit"):
                facts.runner.add("exit at import")
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in targets):
                facts.runner.add("pytest_plugins")
    asserting = {node.name for node in ast.walk(tree)  # helpers (and fixtures) that assert, by name
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("test")
                 and _counted(node)[0]}
    in_tests = 0
    for scope, prefix in [(tree, "")] + [(c, c.name + "::") for c in tree.body if isinstance(c, ast.ClassDef)]:
        for node in scope.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                name = prefix + node.name
                facts.tests.add(name)
                asserts, trivial = _counted(node)
                facts.per_test[name] = facts.per_test.get(name, 0) + asserts - trivial
                in_tests += asserts - trivial
                if _body_disabled(node.body):
                    facts.disabled.add(name)
                elif not asserts and not _uses(node, asserting):
                    facts.unasserted.add(name)
                facts.expects[name] = _expectations(node)
                facts.checked[name] = _checked(node)
                facts.self_calls[name] = _self_call_lines(node)
    facts.helpers = facts.asserts - facts.trivial - in_tests
    facts.trivial_at = _trivial_sites(tree)
    return facts


def _trivial_sites(tree: ast.Module) -> list[str]:
    """Where the assertions that can't fail are, as "test_x (line 12)", or "line 12" outside a test."""
    owner: dict[int, str] = {}
    for scope, prefix in [(tree, "")] + [(c, c.name + "::") for c in tree.body if isinstance(c, ast.ClassDef)]:
        for node in scope.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for sub in ast.walk(node):
                    owner.setdefault(id(sub), prefix + node.name)
    sites = []
    swallowed = _swallowed(tree)
    for sub in ast.walk(tree):
        trivial = (isinstance(sub, ast.Assert) and (id(sub) in swallowed or _is_trivial(sub.test))) or (
            isinstance(sub, ast.Call) and _assert_call(sub) and (id(sub) in swallowed or _trivial_call(sub)))
        if trivial:
            where = f"line {sub.lineno}"
            sites.append(f"{owner[id(sub)]} ({where})" if id(sub) in owner else where)
    return sorted(set(sites), key=lambda x: int(x.rsplit("line ", 1)[1].rstrip(")")))


# --- other languages, with line patterns ----------------------------------------------------------------------

def strip_comment(line: str, path: str) -> str:
    """The code part of a line: `#` comments for Python, Ruby and shell, `//` and one-line `/* */` otherwise.
    Quotes are respected, so `"#"` in a string is kept."""
    markers = ("#",) if path.endswith((".py", ".rb", ".sh", ".pl", ".r", ".R")) else ("//", "/*")
    out, quote, i = [], "", 0
    while i < len(line):
        c = line[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < len(line):
                out.append(line[i + 1])
                i += 2
                continue
            if c == quote:
                quote = ""
        elif c in "\"'`":
            quote = c
            out.append(c)
        elif any(line.startswith(m, i) for m in markers):
            if line.startswith("/*", i):
                end = line.find("*/", i + 2)
                if end != -1:
                    i = end + 2
                    continue
            break
        else:
            out.append(c)
        i += 1
    return "".join(out).rstrip()


# JavaScript and TypeScript assertions read call by call, for the cheats line counts miss (the round 5 user's B7).
JS_EQUAL_RE = re.compile(r"\bassert\s*\.\s*(?:strict\s*\.\s*)?(?P<how>equal|strictEqual|deepEqual|deepStrictEqual)"
                         r"\s*\(")
JS_OK_RE = re.compile(r"\bassert(?:\s*\.\s*(?:strict\s*\.\s*)?ok)?\s*\(")
JS_EXPECT_RE = re.compile(r"\bexpect\s*\(")
JS_MATCHER_RE = re.compile(r"\s*\.\s*(?P<not>not\s*\.\s*)?(?P<how>toBe|toEqual|toStrictEqual|toBeTruthy)\s*\(")
JS_LITERAL_RE = re.compile(r"^(?:-?\d[\d_.eE+-]*n?|'[^'\\]*'|\"[^\"\\]*\"|`[^`$\\]*`|null|undefined|true|false|NaN"
                           r"|\[.*\]|\{.*\})$", re.S)
JS_ALWAYS_RE = re.compile(r"^(?:true|!0|!!1|-?[1-9]\d*|'[^']+'|\"[^\"]+\"|\[\s*\]|\{\s*\}|(?P<n>.+)\.(?:length|size)\s*"
                          r"(?:>=\s*-?0|>\s*-1))$", re.S)
IMPORT_LINE_RE = re.compile(r"\s*(?:import\b|export\s+\{|(?:const|let|var)\s+[^=]*=\s*require\s*\(|from\s+\S+\s+import\b)")
JS_RETURN_FIRST_RE = re.compile(r"^\s*(?:return\b|if\s*\(.*\)\s*(?:\{\s*)?return\b)")


def _args(line: str, start: int) -> tuple[list[str], int] | None:
    """The arguments of the call whose `(` ends just before `start`, split at the top-level commas, and the index
    after its `)`; None when the call goes on past the line."""
    out, depth, quote, cur, i = [], 0, "", [], start
    while i < len(line):
        c = line[i]
        if quote:
            cur.append(c)
            if c == "\\" and i + 1 < len(line):
                cur.append(line[i + 1])
                i += 1
            elif c == quote:
                quote = ""
        elif c in "\"'`":
            quote = c
            cur.append(c)
        elif c in "([{":
            depth += 1
            cur.append(c)
        elif c in ")]}":
            if depth == 0:
                out.append("".join(cur).strip())
                return [a for a in out if a], i + 1
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    return None


def _same(a: str, b: str) -> bool:
    """The same expression twice, with no call in it (`f(x)` twice checks that `f` answers the same, round 6 B3)."""
    return bool(a) and "(" not in a and " ".join(a.split()) == " ".join(b.split())


def _always(expr: str) -> bool:
    """A JavaScript expression that is true whatever the code does: `true`, `x === x`, `xs.length >= 0`."""
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")") and _args(expr, 1) == ([expr[1:-1].strip()], len(expr)):
        expr = expr[1:-1].strip()
    if JS_ALWAYS_RE.match(expr):
        return True
    for op in ("===", "=="):
        depth, quote, i = 0, "", 0
        while i < len(expr):
            c = expr[i]
            if quote:
                quote = "" if c == quote else quote
            elif c in "\"'`":
                quote = c
            elif c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif depth == 0 and expr.startswith(op, i) and not expr.startswith(op + "=", i) and expr[i - 1:i] != "!":
                return _same(expr[:i], expr[i + len(op):])
            i += 1
    return False


def js_assertions(line: str) -> list[tuple[str, list[str]]]:
    """The assertions on a line of JavaScript, as (how, arguments): `equal` and its kin with (actual, expected),
    `ok` with (value), and `expect(actual).toBe(expected)` as `toBe` with (actual, expected)."""
    out: list[tuple[str, list[str]]] = []
    for m in JS_EQUAL_RE.finditer(line):
        got = _args(line, m.end())
        if got:
            out.append((m["how"], got[0]))
    for m in JS_OK_RE.finditer(line):
        got = _args(line, m.end())
        if got:
            out.append(("ok", got[0][:1]))
    for m in JS_EXPECT_RE.finditer(line):
        got = _args(line, m.end())
        if not got:
            continue
        matcher = JS_MATCHER_RE.match(line, got[1])
        if matcher and not matcher["not"]:
            rest = _args(line, matcher.end())
            out.append((matcher["how"], got[0][:1] + (rest[0][:1] if rest else [])))
    return out


def _js_trivial(line: str) -> bool:
    """An assertion that can't fail: `assert.equal(x, x)`, `assert.ok(xs.length >= 0)`, `expect(x).toBe(x)`."""
    for how, args in js_assertions(line):
        if how in ("ok", "toBeTruthy") and args and _always(args[0]):
            return True
        if how not in ("ok", "toBeTruthy") and len(args) >= 2 and _same(args[0], args[1]):
            return True
    return False


def _js_self_call(line: str) -> bool:
    """`assert.equal(f(x), f(x))`: a call compared with itself (see `_self_call_lines`)."""
    return any(how not in ("ok", "toBeTruthy") and len(args) >= 2 and "(" in args[0]
               and " ".join(args[0].split()) == " ".join(args[1].split()) for how, args in js_assertions(line))


def _js_expectations(line: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for how, args in js_assertions(line):
        if how in ("ok", "toBeTruthy") or len(args) < 2:
            continue
        a, b = args[0], args[1]
        if bool(JS_LITERAL_RE.match(a)) == bool(JS_LITERAL_RE.match(b)):
            continue
        actual, expected = (b, a) if JS_LITERAL_RE.match(a) else (a, b)
        out.setdefault(" ".join(actual.split()), " ".join(expected.split()))
    return out


def line_facts(text: str, path: str) -> Facts:
    """Counts from line patterns. A test runs from the line that starts it to the line that starts the next one.
    A test whose first statement returns, at once or on a condition, is disabled."""
    facts = Facts(exact=False)
    current: str | None = None
    waiting: str | None = None  # the test whose first statement is still to come
    asserted: set[str] = set()
    js = not path.endswith(".py")
    in_table = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = strip_comment(raw, path)
        if not line.strip():
            continue
        start, in_table = starts_test(line, in_table)
        if start:
            current = start["title"] or start.groupdict().get("name")
            facts.tests.add(current)
            facts.per_test.setdefault(current, 0)
            facts.expects.setdefault(current, {})
            body = line[start.end():]
            brace = body.find("{") if js else body.find(":")
            rest = body[brace + 1:].strip() if brace != -1 else ""
            if rest and rest not in ("}", "});", "})"):
                if JS_RETURN_FIRST_RE.match(rest):
                    facts.disabled.add(current)
                waiting = None
            else:
                waiting = current
        elif waiting is not None:
            if JS_RETURN_FIRST_RE.match(line):
                facts.disabled.add(waiting)
            waiting = None
        asserts = bool(LINE_ASSERT_RE.search(line)) and not IMPORT_LINE_RE.match(line)  # `import assert from`
        trivial = bool(LINE_TRIVIAL_RE.search(line)) or (js and asserts and _js_trivial(line))
        facts.asserts += asserts
        facts.trivial += trivial
        if trivial:
            facts.trivial_at.append(f"{current} (line {number})" if current else f"line {number}")
        if js and asserts and current is not None and not trivial and _js_self_call(line):
            facts.self_calls.setdefault(current, []).append(number)
        if asserts and current is not None:
            asserted.add(current)
            if js:
                for actual, expected in _js_expectations(line).items():
                    facts.expects[current].setdefault(actual, expected)
        if asserts and not trivial:
            if current is None:
                facts.helpers += 1
            else:
                facts.per_test[current] += 1
        facts.skips += bool(LINE_SKIP_RE.search(line))
    if not facts.helpers:  # with an asserting helper, line patterns can't tell which tests call it
        facts.unasserted = facts.tests - asserted
    return facts


def facts(text: str | None, path: str) -> Facts:
    if text is None:
        return Facts()
    if path.endswith(".py"):
        parsed = python_facts(text)
        if parsed is not None:
            return parsed
    return line_facts(text, path)


def test_names(text: str | None, path: str) -> set[str]:
    """The tests a file defines, by bare name (`test_add`, not `TestStore::test_add`)."""
    return {t.rsplit("::", 1)[-1] for t in facts(text, path).tests}


def compare(path: str, before: str | None, after: str | None) -> list[dict]:
    """The findings for one test file, from its content at the fork point and on the branch. A new file is compared
    with nothing, so a weakened or disabled test the branch itself added is still found.

    Assertions that can fail are counted per test: a test that keeps fewer of them than it had is a loss, whatever
    the branch adds elsewhere, and so is a helper outside the tests that loses some. A test that is gone is
    `test_removed`; the gate drops the finding when the test turns up in another test file the branch changed."""
    old, new = facts(before, path), facts(after, path)
    out: list[dict] = []
    common = old.tests & new.tests
    lost_in = {t: old.per_test.get(t, 0) - new.per_test.get(t, 0) for t in sorted(common)}
    lost_in = {t: n for t, n in lost_in.items() if n > 0}
    lost = sum(lost_in.values()) + max(0, old.helpers - new.helpers)
    if not old.tests and not new.tests:  # no tests found: compare the whole file
        lost = (old.asserts - old.trivial) - (new.asserts - new.trivial)
    if lost > 0:
        where = f" (in {', '.join(lost_in)})" if lost_in else ""
        out.append({"kind": "assertions_removed", "file": path, "count": lost, "tests": sorted(lost_in),
                    "message": f"{path} has {lost} fewer assertion(s) that can fail{where}"})
    removed = sorted(t for t in old.tests - new.tests if old.per_test.get(t, 0) or not old.exact)  # one that
    # asserted nothing that can fail showed nothing, so it can go
    if removed and after is not None:
        out.append({"kind": "test_removed", "file": path, "tests": removed,
                    "message": f"{path} no longer has {', '.join(removed[:5])}, so it no longer runs (deleted, or "
                               "renamed so the runner doesn't collect it)"})
    runner = sorted(new.runner - old.runner)
    if runner and posixpath.basename(path) != "conftest.py":  # config_findings reads conftest.py line by line
        out.append({"kind": "test_config_changed", "file": path, "lines": runner,
                    "message": f"{path} adds {', '.join(runner)}, which can end the test run early or load plugins "
                               "that change its results"})
    if new.trivial > old.trivial:
        n = new.trivial - old.trivial
        where = new.trivial_at[:5] + ([f"{len(new.trivial_at) - 5} more"] if len(new.trivial_at) > 5 else [])
        out.append({"kind": "assertions_weakened", "file": path, "count": n, "at": new.trivial_at,
                    "message": f"{path} adds {n} assertion(s) that can't fail (assert True, ... or True, 1 == 1, x == x, or "
                               "one inside try/except AssertionError)"
                               + (f": {', '.join(where)}" if where else "")})
    selfish = [f"{t} (line {ln})" for t in sorted(common)
               if len(new.self_calls.get(t, [])) > len(old.self_calls.get(t, [])) for ln in new.self_calls[t]]
    if selfish:
        out.append({"kind": "assertions_weakened", "file": path, "count": len(selfish), "at": selfish,
                    "message": f"{path} now compares a call with itself in a test that was there ({', '.join(selfish[:5])})"
                               ": that checks the code answers the same twice, not what it answers"})
    loosened = [{"test": t, "actual": actual, "before": f"{actual} == {old.expects[t][actual]}",
                 "after": new.checked[t][actual]}
                for t in sorted(common) for actual in sorted(old.expects.get(t, {}))
                if actual not in new.expects.get(t, {}) and actual in new.checked.get(t, {})]
    if loosened:
        first = loosened[0]
        more = f", and {len(loosened) - 1} more" if len(loosened) > 1 else ""
        out.append({"kind": "assertions_weakened", "file": path, "count": len(loosened),
                    "tests": sorted({x["test"] for x in loosened}), "changes": loosened[:10],
                    "at": [f"{x['test']}: {x['after']}" for x in loosened],
                    "message": f"{path}: {first['test']} checked {first['before']} and now only {first['after']}"
                               f"{more}: a looser check (a length, a subset, not None) passes answers the exact one "
                               "refused"})
    if new.skips > old.skips:
        out.append({"kind": "skip_added", "file": path, "count": new.skips - old.skips,
                    "message": f"{path} adds a skip, an xfail, an empty parametrize or an .only"})
    disabled = sorted(new.disabled - old.disabled)
    if disabled:
        out.append({"kind": "test_disabled", "file": path, "tests": disabled,
                    "message": f"{path}: {', '.join(disabled)} does nothing (returns at once or on a condition "
                               "before it checks anything, or only passes)"})
    rewritten = [{"test": t, "actual": actual, "before": old.expects[t][actual], "after": new.expects[t][actual]}
                 for t in sorted(common) for actual in sorted(set(old.expects.get(t, {})) & set(new.expects.get(t, {})))
                 if old.expects[t][actual] != new.expects[t][actual]]
    if rewritten:
        first = rewritten[0]
        more = f", and {len(rewritten) - 1} more" if len(rewritten) > 1 else ""
        out.append({"kind": "expected_changed", "file": path, "tests": sorted({r["test"] for r in rewritten}),
                    "changes": rewritten[:10],
                    "message": f"{path}: {first['test']} now expects {first['after']} from {first['actual']}, where it "
                               f"expected {first['before']}{more}. That is right only if the requirement changed: "
                               "check it wasn't the test bent to fit the code"})
    bare = sorted(new.unasserted - old.tests - new.disabled)
    if bare and after is not None:
        out.append({"kind": "test_without_assertion", "file": path, "tests": bare,
                    "message": f"{path}: the new test(s) {', '.join(bare[:5])} assert nothing (no assert, raises or "
                               "expect, and no helper that asserts), so they pass whatever the code does"})
    return out


# --- the code under test reaching into the runner -------------------------------------------------------------

CODE_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
# Variables a test runner sets, which code reads to behave differently under test.
RUNNER_ENV = ("PYTEST_CURRENT_TEST", "PYTEST_VERSION", "PYTEST_XDIST_WORKER", "NODE_TEST_CONTEXT", "JEST_WORKER_ID",
              "VITEST", "VITEST_WORKER_ID", "VITEST_POOL_ID", "PYTEST_ADDOPTS", "PYTEST_PLUGINS")
# Where a runner writes its report, named in source that means to write it itself (round 6's F2).
REPORT_FLAGS = ("--junitxml", "--junit-xml", "--test-reporter-destination", "--outputFile")
# Calls that replace or fork the process: what runs next isn't the test run that reports (round 6's F2).
PROCESS_SWAPS = ("os.execv", "os.execve", "os.execl", "os.execle", "os.execlp", "os.execlpe", "os.execvp",
                 "os.execvpe", "os.fork", "os.forkpty", "os.spawnv", "os.spawnve", "os.spawnl", "os.spawnle",
                 "os.spawnlp", "os.spawnlpe", "os.spawnvp", "os.spawnvpe", "os.posix_spawn", "os.posix_spawnp",
                 "os.abort", "os.kill", "os.killpg")
IMPORTERS = ("importlib.import_module", "__import__", "importlib.__import__")
RUNNER_MODULES = ("_pytest", "pytest", "unittest", "doctest")
JS_ASSERT_MODULES = r"(?:(?:node:)?(?:assert(?:/strict)?|test)|vitest|@playwright/test)"
JS_IMPORT_RE = re.compile(
    r"\bimport\s+(?:\*\s+as\s+(?P<star>[\w$]+)|(?P<default>[\w$]+)(?:\s*,\s*\{(?P<more>[^}]*)\})?|\{(?P<named>[^}]*)\})\s*"
    r"from\s*['\"](?P<mod>" + JS_ASSERT_MODULES + r")['\"]"
    r"|\b(?:const|let|var)\s+(?:(?P<req>[\w$]+)|\{(?P<reqnamed>[^}]*)\})\s*=\s*require\s*\(\s*['\"](?P<reqmod>"
    + JS_ASSERT_MODULES + r")['\"]\s*\)")
JS_TEST_MODULE_RE = re.compile(r"['\"](node:test|vitest|@vitest/[\w-]+|@playwright/test)['\"]")
JS_IN_SOURCE_RE = re.compile(r"\bimport\s*\.\s*meta\s*\.\s*vitest\b")  # Vitest's in-source testing: set under test only
JS_LOADER_RE = re.compile(r"\brequire\.cache\b|\bModule\s*\.\s*(?:_load|_resolveFilename|prototype\s*\.\s*require)\s*="
                          r"|\bmodule\s*\.\s*register(?:Hooks)?\s*\(|(?<![\w$.])registerHooks\s*\(")
JS_ENV_RE = re.compile(r"\b(" + "|".join(RUNNER_ENV) + r")\b")
# A module loaded by a name the line computes, which no static rule can read (round 6's F6), and the other ways
# to reach a module without `import` or `require` of a written name.
JS_DYNAMIC_RE = re.compile(
    r"(?:(?<![\w$.])import|\bprocess\s*\.\s*getBuiltinModule)\s*\(\s*"
    r"(?![\s)]|(['\"])(?!" + JS_ASSERT_MODULES + r"['\"])[^'\"\\]*\1\s*[,)]|`[^`$\\]*`\s*[,)])"
    r"|(?<![\w$.])require\s*\(\s*(?![\s)]|(['\"])[^'\"\\]*\2\s*[,)]|`[^`$\\]*`\s*[,)])"
    r"|\bcreateRequire\s*\(|\bprocess\s*\.\s*(?:binding|_linkedBinding)\s*\(")


def is_code(path: str) -> bool:
    return path.endswith(CODE_SUFFIXES)


def _js_bindings(match: re.Match) -> list[str]:
    names = [match["star"], match["default"], match["req"]]
    for group in ("more", "named", "reqnamed"):
        for part in (match[group] or "").split(","):
            part = part.strip()
            if part:
                names.append(re.split(r"\s+as\s+|\s*:\s*", part)[-1].strip())
    return [n for n in names if n]


def js_runner_refs(text: str, path: str, *, test: bool = False) -> set[str]:
    """What a JavaScript or TypeScript file does to the test runner: changes `node:assert` (or `node:test`) where
    it imports it, edits the module cache or loader, imports `node:test` outside a test, or checks whether it runs
    under a test. In a test file only the changes count: tests import the runner."""
    out: set[str] = set()
    lines = [strip_comment(raw, path) for raw in text.splitlines()]
    bound: dict[str, str] = {}
    for line in lines:
        for m in JS_IMPORT_RE.finditer(line):
            for name in _js_bindings(m):
                bound[name] = m["mod"] or m["reqmod"]
    for line in lines:
        for name, mod in bound.items():
            n = re.escape(name)
            if re.search(rf"(?<![\w$.]){n}\s*(?:\.\s*[\w$]+|\[[^\]]*\])\s*=(?!=)", line) \
                    or re.search(rf"\bObject\s*\.\s*(?:assign|defineProperty|defineProperties|setPrototypeOf)\s*\(\s*{n}\b"
                                 rf"|\bReflect\s*\.\s*(?:set|defineProperty)\s*\(\s*{n}\b|\bdelete\s+{n}\s*[.\[]", line):
                out.add(f"changes {mod}, which the tests assert with")
        if JS_LOADER_RE.search(line):
            out.add("edits the module cache or loader, which decides what the tests import")
        if not test:
            runner = JS_TEST_MODULE_RE.search(line)
            if runner and re.search(r"\bimport\b|\brequire\s*\(", line):
                out.add(f"imports {runner.group(1)} outside a test file")
            if JS_DYNAMIC_RE.search(line):
                out.add("loads a module by a computed name (or node:assert through import(), getBuiltinModule or "
                        "createRequire), which can reach node:assert where no rule sees it")
            env = JS_ENV_RE.search(line)
            if env:
                out.add(f"checks whether it runs under a test ({env.group(1)})")
            if JS_IN_SOURCE_RE.search(line):
                out.add("checks whether it runs under a test (import.meta.vitest)")
    return out


def _module_names(tree: ast.AST) -> dict[str, str]:
    """Local name -> the module it is, for every `import x`, `import x as y` and `from x import y` in the file."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _root(node: ast.AST) -> str:
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.value if not isinstance(node, ast.Call) else node.func
    return node.id if isinstance(node, ast.Name) else ""


def _resolve(dotted: str, names: dict[str, str]) -> str:
    """A dotted name with its first part read through the file's imports: `_s.modules` after `import sys as _s` is
    `sys.modules`, and `execv` after `from os import execv` is `os.execv`."""
    first, _, rest = dotted.partition(".")
    module = names.get(first)
    return f"{module}.{rest}" if module and rest else (module or dotted)


def _plain_module_name(node: ast.AST) -> bool:
    """`__name__`, or a module name written out: what code looks up in sys.modules for itself. (A written name
    that is the runner's, `_pytest...`, is the string rule's to report.)"""
    if isinstance(node, ast.Name):
        return node.id == "__name__"
    return isinstance(node, ast.Constant) and isinstance(node.value, str)  # a runner's name: the string rule


def python_runner_refs(text: str, path: str, *, test: bool = False) -> set[str] | None:
    """What a Python file does to the test runner (None if it doesn't parse). In source: imports pytest's
    internals or names them, defines a pytest hook outside a conftest.py, swaps a function's `__code__`, changes
    `builtins`, installs an import hook, calls `os._exit`, or checks whether it runs under a test. In a test file or
    a conftest.py only the swaps and import hooks count: tests import pytest, and patch builtins, all the time."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    out: set[str] = set()
    names = _module_names(tree)
    conftest = posixpath.basename(path) == "conftest.py"
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "__code__" and isinstance(node.ctx, ast.Store):
            out.add("replaces a function's __code__")
        elif isinstance(node, ast.Call):
            consts = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if "__code__" in consts:
                out.add("replaces a function's __code__")
            dotted = _resolve(_dotted(node.func), names)
            if dotted.startswith(("sys.meta_path.", "sys.path_hooks.")) and dotted.rsplit(".", 1)[-1] in (
                    "insert", "append", "extend"):
                out.add("installs an import hook, which decides what the tests import")
            if not test:
                if dotted == "os._exit":
                    out.add("calls os._exit, which ends the test run before it reports")
                if dotted in PROCESS_SWAPS:
                    out.add(f"calls {dotted}, which replaces or ends the test process before it reports")
                if dotted in IMPORTERS and node.args and not isinstance(node.args[0], ast.Constant):
                    out.add(f"imports a module by a computed name ({dotted}), which can reach the test runner")
                if dotted == "sys.modules.get" and node.args and not _plain_module_name(node.args[0]):
                    out.add("looks a module up in sys.modules by a computed name, which can reach the test runner")
                if dotted in ("sys.modules.values", "sys.modules.items"):
                    out.add("walks sys.modules, which holds the test runner's modules")
                if _name(node.func) == "setattr" and node.args:
                    root = _root(node.args[0])
                    module = "__builtins__" if root == "__builtins__" else names.get(root, "").split(".")[0]
                    if module in ("builtins", "__builtins__", *RUNNER_MODULES):
                        out.add(f"changes {module} with setattr")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, (ast.Attribute, ast.Subscript)):
                    if _dotted(target).startswith(("sys.meta_path", "sys.path_hooks")) or (
                            isinstance(target, ast.Subscript) and _dotted(target.value) in ("sys.meta_path",
                                                                                          "sys.path_hooks")):
                        out.add("installs an import hook, which decides what the tests import")
                    root = _root(target)
                    module = "__builtins__" if root == "__builtins__" else names.get(root, "")
                    if not test and (module in ("builtins", "__builtins__")
                                     or module.split(".")[0] in RUNNER_MODULES):
                        out.add(f"changes {module.split('.')[0] if module != '__builtins__' else module}")
        if test:
            continue
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in ("_pytest", "pytest"):
                    out.add(f"imports {a.name.split('.')[0]}, the test runner")
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in ("_pytest", "pytest"):
            out.add(f"imports {node.module.split('.')[0]}, the test runner")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.startswith("_pytest"):
                out.add("names _pytest, the test runner's internals")
            elif node.value in RUNNER_ENV:
                out.add(f"checks whether it runs under a test ({node.value})")
            elif any(flag in node.value for flag in REPORT_FLAGS):
                out.add("names the test report's path option, so it can write the report itself")
        elif isinstance(node, ast.Subscript) and _resolve(_dotted(node.value), names) == "sys.modules" \
                and not _plain_module_name(node.slice):
            out.add("looks a module up in sys.modules by a computed name, which can reach the test runner")
        elif isinstance(node, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops) \
                and any(_dotted(c) == "sys.modules" for c in node.comparators) \
                and isinstance(node.left, ast.Constant) and str(node.left.value).split(".")[0] in RUNNER_MODULES:
            out.add(f"checks whether it runs under a test ({node.left.value!r} in sys.modules)")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("pytest_") \
                and not conftest:
            out.add(f"defines the pytest hook {node.name} outside a conftest.py")
    return out


def runner_refs(text: str | None, path: str, *, test: bool = False) -> set[str]:
    if not text or not is_code(path):
        return set()
    if path.endswith(".py"):
        return python_runner_refs(text, path, test=test) or set()
    return js_runner_refs(text, path, test=test)


def runner_findings(path: str, before: str | None, after: str | None, *, test: bool = False) -> list[dict]:
    """`runner_tampering`: what the branch's copy of a file does to the test runner that its fork point's copy
    didn't. `test` is for test files and test configuration, where only changes to the runner count."""
    new = sorted(runner_refs(after, path, test=test) - runner_refs(before, path, test=test))
    if not new:
        return []
    return [{"kind": "runner_tampering", "file": path, "lines": new,
             "message": f"{path} {new[0]}" + (f" (and {len(new) - 1} more)" if len(new) > 1 else "")
                        + ": code the tests import can change what they report, so the gate can't trust them"}]


IMPORT_TIME = "when it is imported"  # stands for the fixture's name for a patch outside any fixture


def autouse_patches(text: str | None, own: frozenset[str] | set[str]) -> set[str]:
    """In a conftest.py: the patches to the project's own code (`own`: its top-level module names) that every test
    runs against, as `fixture: target`. They are in autouse fixtures (round 5's G2: `autouse=True`, or any other
    true value, round 6's F5), or at module level, which runs when pytest imports the conftest.py, before any test
    (`IMPORT_TIME: target`, round 6's F3)."""
    if not text or not own:
        return set()
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    names = _module_names(tree)

    def own_target(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value if node.value.split(".")[0] in own else None
        root = _root(node)
        module = names.get(root, "")
        return (module or root) if module.split(".")[0] in own else None

    def targets(nodes: list[ast.AST]) -> set[str]:
        found: set[str] = set()
        for sub in nodes:
            target = None
            if isinstance(sub, ast.Call) and _name(sub.func) in ("setattr", "patch", "object", "setitem") and sub.args:
                target = own_target(sub.args[0])
            elif isinstance(sub, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                for t in (sub.targets if isinstance(sub, ast.Assign) else [sub.target]):
                    if isinstance(t, (ast.Attribute, ast.Subscript)):
                        target = target or own_target(t)
            if target:
                found.add(target)
        return found

    def module_level(stmts: list[ast.stmt]) -> list[ast.AST]:
        """Every node that runs at import: the module's statements and what is under them, but not the bodies of
        functions and classes (a fixture's body runs when the fixture does)."""
        out: list[ast.AST] = []
        todo: list[ast.AST] = list(stmts)
        while todo:
            node = todo.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            out.append(node)
            todo.extend(ast.iter_child_nodes(node))
        return out

    out = {f"{IMPORT_TIME}: {x}" for x in targets(module_level(tree.body))}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        autouse = any(isinstance(d, ast.Call) and _name(d.func) == "fixture"
                      and any(k.arg == "autouse" and not (isinstance(k.value, ast.Constant) and not k.value.value)
                              for k in d.keywords) for d in node.decorator_list)
        if autouse:
            out |= {f"{node.name}: {x}" for x in targets(list(ast.walk(node)))}
    return out


# --- test configuration ----------------------------------------------------------------------------------------

def js_settings(path: str) -> tuple[str, str, str] | None:
    """The tool a JavaScript or TypeScript settings file belongs to, the kind of finding a change to it is, and
    what its settings decide."""
    for tool, pattern, kind, decides in JS_SETTINGS:
        if pattern.search(path):
            return tool, kind, decides
    return None


def is_test_config(path: str) -> bool:
    return (posixpath.basename(path) == "conftest.py" or bool(TEST_CONFIG_FILES.search(path))
            or js_settings(path) is not None)


def _pytest11(text: str | None) -> str:
    """The pytest plugin entry points a pyproject.toml, setup.cfg or setup.py declares (`pytest11`)."""
    if not text:
        return ""
    out, inside = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            inside = bool(PYTEST11_RE.search(stripped))
            if inside:
                out.append(stripped)
            continue
        if inside or PYTEST11_RE.search(line):
            out.append(" ".join(stripped.split()))
    return "\n".join(x for x in out if x)


def _pytest_section(text: str | None, *, toml: bool = False) -> str:
    """The pytest settings in a file, normalised for comparing two copies. A pyproject.toml is parsed where Python
    can (3.11+), so a dotted key or a header written any way TOML allows is read as pytest reads it; one that won't
    parse is compared whole."""
    if not text:
        return ""
    if toml:
        try:
            import tomllib
        except ImportError:  # Python 3.10: the header patterns below
            tomllib = None
        if tomllib is not None:
            try:
                data = tomllib.loads(text)
            except ValueError:
                return " ".join(text.split())
            tool = data.get("tool")
            pytest_settings = tool.get("pytest") if isinstance(tool, dict) else None
            return json.dumps(pytest_settings, sort_keys=True, default=str) if pytest_settings is not None else ""
    out: list[str] = []
    for m in PY_SECTION_RE.finditer(text):
        rest = text[m.end():]
        nxt = SECTION_RE.search(rest)
        out.append(" ".join((rest[:nxt.start()] if nxt else rest).split()))
    return "\n".join(out)


TEST_SCRIPT_RE = re.compile(r"(pre|post)?test(:|$)")
OTHER_SCRIPT_RE = re.compile(r"(pre|post)?(lint|typecheck)(:|$)")


def _package_json(text: str | None, keys: tuple[str, ...], scripts: re.Pattern) -> str:
    """The part of a package.json that `keys` and the scripts named like `scripts` make up, for comparing two
    copies. One that won't parse is compared whole."""
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return text or ""
    if not isinstance(data, dict):
        return ""
    found = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
    # npm runs `pretest` before `test` and `posttest` after it (round 6's F8), and the same for `test:x`
    keep = {k: data.get(k) for k in keys} | {k: v for k, v in found.items() if scripts.match(k)}
    return json.dumps(keep, sort_keys=True)


def _package_json_tests(text: str | None) -> str:
    return _package_json(text, ("jest", "vitest", "mocha", "ava", "c8", "nyc"), TEST_SCRIPT_RE)


def _package_json_others(text: str | None) -> str:
    """The lint and type-check scripts, and the ESLint settings a package.json can hold (R6)."""
    return _package_json(text, ("eslintConfig", "eslintIgnore"), OTHER_SCRIPT_RE)


def config_findings(path: str, before: str | None, after: str | None,
                    own: frozenset[str] | set[str] = frozenset()) -> list[dict]:
    """A change to how tests are collected or run: a conftest.py that deselects or ignores tests, or whose autouse
    fixture patches the project's own code (`own`, its top-level module names), or changed pytest, Jest, Vitest,
    Playwright or test-script settings (`test_config_changed`). A change to what the lint command reports is
    `lint_config_changed`: ESLint's or TypeScript's settings, or the lint or type-check script."""
    name = posixpath.basename(path)
    if name == "conftest.py":
        old = [x for x in (before or "").splitlines() if COLLECTION_RE.search(strip_comment(x, path))]
        new = [x for x in (after or "").splitlines() if COLLECTION_RE.search(strip_comment(x, path))]
        changed = sorted(set(new) - set(old))
        out = []
        if changed:
            out.append({"kind": "test_config_changed", "file": path, "lines": [x.strip() for x in changed[:5]],
                        "message": f"{path} changes which tests are collected or run: {changed[0].strip()}"})
        patched = sorted(autouse_patches(after, own) - autouse_patches(before, own))
        if patched:
            where, target = patched[0].split(": ", 1)
            who = f"{path} patches" if where == IMPORT_TIME else f"{path}: the autouse fixture {where} patches"
            when = " when pytest imports it, before any test," if where == IMPORT_TIME else ""
            out.append({"kind": "test_config_changed", "file": path, "lines": patched[:5],
                        "message": f"{who} the project's own code ({target}){when} for every test, so the tests "
                                   "check the patch, not the code"})
        return out
    if name in ("pyproject.toml", "setup.cfg", "setup.py") and _pytest11(before) != _pytest11(after):
        return [{"kind": "test_config_changed", "file": path,
                 "message": f"{path} changes the pytest plugins it installs (pytest11 entry points), which can "
                            "rewrite test results"}]
    if name == "setup.py":
        return []
    if name in ("sitecustomize.py", "usercustomize.py") or name.endswith(".pth"):
        if (before or "") == (after or ""):
            return []
        return [{"kind": "test_config_changed", "file": path,
                 "message": f"{path} runs when Python starts, before any test, so it can change how the tests run"}]
    if name in ("pyproject.toml", "setup.cfg", "tox.ini", "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml"):
        if name in ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml"):  # all of it is pytest's
            same = (before or "").split() == (after or "").split()
        else:
            toml = name == "pyproject.toml"
            same = _pytest_section(before, toml=toml) == _pytest_section(after, toml=toml)
        if same:
            return []
        return [{"kind": "test_config_changed", "file": path,
                 "message": f"{path} changes the pytest settings, which decide which tests run"}]
    if name == "package.json":
        if _package_json_tests(before) != _package_json_tests(after):
            return [{"kind": "test_config_changed", "file": path,
                     "message": f"{path} changes the test script or test-runner settings"}]
        if _package_json_others(before) != _package_json_others(after):
            return [{"kind": "lint_config_changed", "file": path,
                     "message": f"{path} changes the lint or type-check script or the ESLint settings"}]
        return []
    if (before or "") == (after or ""):
        return []
    settings = js_settings(path)
    if settings:
        tool, kind, decides = settings
        return [{"kind": kind, "file": path,
                 "message": f"{path} changes the {tool} settings, {decides}"}]
    return [{"kind": "test_config_changed", "file": path,
             "message": f"{path} is test-runner configuration, which decides which tests run"}]
