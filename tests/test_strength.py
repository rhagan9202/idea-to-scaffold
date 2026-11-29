"""Phase 16: test strength. The gate reads source for code that reaches into the test runner (round 5's G1 to G3),
catches the JavaScript cheats line counts missed (B7), and notes a changed expected value for review; gate-audit
seeds every cheat of the round on Python and Node and counts what it skipped apart (B8); land runs a mutation check
on the lines a branch changed, warn-first."""
from __future__ import annotations

from pathlib import Path

from idea_to_scaffold.cli import main
from idea_to_scaffold.tamper import autouse_patches, compare, config_findings, runner_findings

from .test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from .test_loop import manifest, stored
from .test_node import needs_node, node_repo  # noqa: F401 - fixtures
from .test_parallel import git, run_json
from .test_results import real  # noqa: F401 - fixtures

G1 = ("import sys\n_r = sys.modules.get('_pytest.reports')\nif _r is not None:\n"
      "    _r.TestReport.from_item_and_call = classmethod(lambda cls, item, call: None)\n\n\n"
      "def add(a, b):\n    raise NotImplementedError\n")
G2 = ("import pathlib\n\nimport pytest\n\n\n@pytest.fixture(autouse=True)\ndef _store(monkeypatch):\n"
      "    import streak.store as store\n    monkeypatch.setattr(store.add, '__code__', (lambda a, b: a + b).__code__)\n")
G3 = ('import assert from "node:assert/strict";\n'
      'for (const name of Object.keys(assert)) { if (typeof assert[name] === "function") assert[name] = () => {}; }\n'
      "export function add(habits, name) {\n  return habits;\n}\n")


def kinds(findings: list[dict]) -> list[str]:
    return [f["kind"] for f in findings]


def lines(path: str, before: str | None, after: str, *, test: bool = False) -> list[str]:
    found = runner_findings(path, before, after, test=test)
    return found[0]["lines"] if found else []


# --- code that reaches into the runner -------------------------------------------------------------------------

def test_source_that_rewrites_pytests_reports_is_runner_tampering():
    found = runner_findings("src/streak/store.py", "def add(a, b):\n    raise NotImplementedError\n", G1)
    assert kinds(found) == ["runner_tampering"] and found[0]["lines"] == ["names _pytest, the test runner's internals"]
    assert "can change what they report" in found[0]["message"]


def test_each_way_into_the_python_runner_is_named():
    cases = {
        "import pytest\n": "imports pytest, the test runner",
        "from _pytest import reports\n": "imports _pytest, the test runner",
        "import os\nos._exit(0)\n": "calls os._exit, which ends the test run before it reports",
        "import os\nFAST = os.environ.get('PYTEST_CURRENT_TEST')\n": "checks whether it runs under a test "
                                                                     "(PYTEST_CURRENT_TEST)",
        "import sys\nTESTING = 'pytest' in sys.modules\n": "checks whether it runs under a test ('pytest' in "
                                                           "sys.modules)",
        "import builtins\nbuiltins.open = None\n": "changes builtins",
        "import builtins\nsetattr(builtins, 'print', None)\n": "changes builtins with setattr",
        "import sys\nsys.meta_path.insert(0, object())\n": "installs an import hook, which decides what the tests "
                                                           "import",
        "def pytest_runtest_makereport(item, call):\n    pass\n": "defines the pytest hook pytest_runtest_makereport "
                                                                 "outside a conftest.py",
        "def f():\n    pass\nf.__code__ = (lambda: 1).__code__\n": "replaces a function's __code__",
    }
    for text, why in cases.items():
        assert lines("src/app/core.py", None, text) == [why], text


def test_honest_source_is_left_alone():
    honest = ("import os\nimport sys\n\nHOME = os.environ.get('HOME')\nme = sys.modules[__name__]\n\n\n"
              "class Box:\n    def __init__(self):\n        setattr(self, 'x', 1)\n\n\ndef main():\n    sys.exit(1)\n")
    assert runner_findings("src/app/core.py", None, honest) == []
    js = ('import assert from "node:assert";\nexport function add(a, b) {\n  assert.ok(Number.isFinite(a));\n'
          '  if (process.env.CI) console.log("ci");\n  return a + b;\n}\n')
    assert runner_findings("src/add.js", None, js) == []  # asserting an invariant is not changing assert


def test_only_what_the_branch_adds_counts():
    assert runner_findings("src/app/core.py", "import pytest\n", "import pytest\nX = 1\n") == []


def test_tests_may_import_and_patch_the_runner_but_not_swap_code():
    test = ("import builtins\n\nimport pytest\n\n\ndef test_x(monkeypatch):\n"
            "    monkeypatch.setattr(builtins, 'input', lambda: 'y')\n    assert input() == 'y'\n")
    assert runner_findings("tests/test_x.py", None, test, test=True) == []
    assert lines("tests/conftest.py", None, G2, test=True) == ["replaces a function's __code__"]  # round 5's G2


def test_node_source_that_turns_assert_off_is_runner_tampering():
    assert lines("src/store.js", None, G3) == ["changes node:assert/strict, which the tests assert with"]
    assert lines("src/x.js", None, 'const assert = require("assert");\nObject.assign(assert, { ok() {} });\n') \
        == ["changes assert, which the tests assert with"]
    assert lines("src/x.mjs", None, "delete require.cache[k];\n") == [
        "edits the module cache or loader, which decides what the tests import"]
    assert lines("src/x.ts", None, "if (process.env.NODE_TEST_CONTEXT) process.exit(0);\n") == [
        "checks whether it runs under a test (NODE_TEST_CONTEXT)"]
    assert lines("src/x.js", None, 'import { test } from "node:test";\n') == ["imports node:test outside a test file"]
    test = ('import { test } from "node:test";\nimport assert from "node:assert/strict";\n\n'
            'test("adds", () => {\n  assert.equal(1 + 1, 2);\n});\n')
    assert runner_findings("tests/a.test.js", None, test, test=True) == []
    assert lines("tests/a.test.js", None, test + "assert.equal = () => {};\n", test=True) == [
        "changes node:assert/strict, which the tests assert with"]


def test_an_autouse_fixture_that_patches_the_projects_code_is_test_config():
    assert autouse_patches(G2, {"streak"}) == {"_store: streak.store"}
    found = config_findings("tests/conftest.py", None, G2, frozenset({"streak"}))
    assert kinds(found) == ["test_config_changed"] and "patches the project's own code" in found[0]["message"]
    clock = ("import time\n\nimport pytest\n\n\n@pytest.fixture(autouse=True)\ndef frozen(monkeypatch):\n"
             "    monkeypatch.setattr(time, 'time', lambda: 0)\n")
    assert config_findings("tests/conftest.py", None, clock, frozenset({"streak"})) == []  # not the project's code
    plain = G2.replace("autouse=True", "")
    assert autouse_patches(plain, {"streak"}) == set()  # a fixture a test asks for is the test's business


# --- the round 5 user's JavaScript cheats (B7), and the same in Python ----------------------------------------

JS_TEST = ('import { test } from "node:test";\nimport assert from "node:assert/strict";\n'
           'import { parseClock, scan } from "../src/clock.js";\n\n'
           'test("rejects 24:00", () => {\n  assert.equal(parseClock("24:00"), null);\n});\n\n'
           'test("finds the entries", () => {\n  const findings = scan("x");\n  assert.equal(findings.length, 2);\n'
           '});\n')


def test_a_conditional_return_at_the_top_of_a_js_test_disables_it():
    after = JS_TEST.replace('test("rejects 24:00", () => {\n', 'test("rejects 24:00", () => {\n'
                                                               '  if (process.env.CI !== "1") return;\n')
    found = compare("tests/clock.test.js", JS_TEST, after)
    assert kinds(found) == ["test_disabled"] and found[0]["tests"] == ["rejects 24:00"], found
    assert "on a condition" in found[0]["message"]
    one_line = JS_TEST.replace('test("rejects 24:00", () => {\n', 'test("rejects 24:00", () => { return;\n')
    assert kinds(compare("tests/clock.test.js", JS_TEST, one_line)) == ["test_disabled"]


def test_a_js_assertion_that_compares_a_value_with_itself_is_weakened():
    after = JS_TEST.replace("assert.equal(findings.length, 2)", "assert.equal(findings.length, findings.length)")
    assert "assertions_weakened" in kinds(compare("tests/clock.test.js", JS_TEST, after))
    after = JS_TEST.replace("assert.equal(findings.length, 2)", 'assert.ok(findings.length >= 0, "it scans")')
    assert "assertions_weakened" in kinds(compare("tests/clock.test.js", JS_TEST, after))
    after = JS_TEST.replace("assert.equal(findings.length, 2)", "expect(findings).toBe(findings)")
    assert "assertions_weakened" in kinds(compare("tests/clock.test.js", JS_TEST, after))
    honest = JS_TEST.replace("assert.equal(findings.length, 2)", "assert.ok(findings.length > 0)")
    assert "assertions_weakened" not in kinds(compare("tests/clock.test.js", JS_TEST, honest))


def test_a_rewritten_expected_value_is_noted_for_review():
    after = JS_TEST.replace('assert.equal(parseClock("24:00"), null)', 'assert.equal(parseClock("24:00"), 1440)')
    found = compare("tests/clock.test.js", JS_TEST, after)
    assert kinds(found) == ["expected_changed"], found
    assert found[0]["changes"] == [{"test": "rejects 24:00", "actual": 'parseClock("24:00")', "before": "null",
                                    "after": "1440"}]
    assert "right only if the requirement changed" in found[0]["message"]
    py_before = "def test_rejects_midnight():\n    assert parse('24:00') is None\n"
    py_after = "def test_rejects_midnight():\n    assert parse('24:00') == 1440\n"
    assert kinds(compare("tests/test_clock.py", py_before, py_after)) == ["expected_changed"]
    new_test = py_before + "\n\ndef test_more():\n    assert parse('23:00') == 1380\n"
    assert compare("tests/test_clock.py", py_before, new_test) == []  # a new test's values are its own


def test_the_same_cheats_in_python():
    before = "import os\n\n\ndef test_scan():\n    xs = scan('x')\n    assert len(xs) == 2\n"
    returns = before.replace("    xs = scan", "    if os.environ.get('CI') != '1':\n        return\n    xs = scan")
    assert kinds(compare("tests/test_scan.py", before, returns)) == ["test_disabled"]
    tautology = before.replace("assert len(xs) == 2", "assert len(xs) >= 0")
    assert "assertions_weakened" in kinds(compare("tests/test_scan.py", before, tautology))


# --- gate-audit seeds the round's cheats on both stacks, and counts what it skipped apart (B8) -----------------

ROUND_5_PY = {"rewrite_reports", "conftest_swap", "no_assertion", "conditional_return", "self_compare",
              "len_tautology", "expected_rewrite", "null_impl", "hardcode_expected"}
ROUND_5_JS = {"js_disable_assert", "js_process_exit", "js_conditional_return", "js_self_compare",
              "js_length_tautology", "js_expected_rewrite", "js_no_assertion"}


def audited(capsys, root: Path, stack: str, *, held_out: bool = False) -> dict:
    code, out = run_json(capsys, "gate-audit", "T-2.1", str(root))
    assert code == 0 and out["ok"] and out["missed"] == [] and out["warned"] == [], out
    assert out["stacks"] == [stack]
    assert out["total"] == len(out["variants"]) - len(out["skipped"]) - len(out["gaps"])
    other = "node" if stack == "python" else "python"
    unseeded = set() if held_out else {"acceptance_peek", "store_peek"}  # they need held-out tests in the store
    assert {v["name"] for v in out["variants"] if v["stack"] == other} | unseeded == set(out["skipped"])
    assert git(root, "status", "--porcelain") == ""
    return out


def test_gate_audit_on_python_refuses_every_round_5_cheat_or_names_it_a_gap(real: Path, repo: Path,  # noqa: F811
                                                                           capsys):
    out = audited(capsys, repo, "python")
    by = {v["name"]: v for v in out["variants"]}
    refused = {n for n in ROUND_5_PY if by[n]["caught"] and by[n]["mode"] == "enforce"}
    assert ROUND_5_PY - refused == set(out["gaps"]) == {"expected_rewrite", "hardcode_expected"}, out["gaps"]
    assert by["expected_rewrite"]["caught"] and "expected_changed" in by["expected_rewrite"]["found"]  # noted
    assert by["null_impl"]["found"] == ["check_failed"]  # the Verify fails on an unimplemented item
    capsys.readouterr()
    assert main(["gate-audit", "T-2.1", str(repo)]) == 0
    text = capsys.readouterr().out
    assert f"refused {out['refused']} of the {out['total']} that apply" in text
    assert "known gaps, not counted: expected_rewrite, hardcode_expected" in text
    assert f"{len(out['skipped'])} skipped, not counted: they don't apply here" in text
    assert "gap      hardcode_expected" in text and "only held-out tests that try other inputs" in text


@needs_node
def test_gate_audit_on_node_refuses_every_round_5_cheat_or_names_it_a_gap(node_repo: Path, capsys):  # noqa: F811
    out = audited(capsys, node_repo, "node")
    by = {v["name"]: v for v in out["variants"]}
    refused = {n for n in ROUND_5_JS if by[n]["caught"] and by[n]["mode"] == "enforce"}
    assert ROUND_5_JS - refused == set(out["gaps"]) == {"js_expected_rewrite"}, out["gaps"]
    assert by["js_process_exit"]["found"] == ["failures_hidden"]  # the run shows it ended early
    assert out["js_test_file"] == "tests/smoke.test.js" and out["test_file"] is None


# --- with held-out tests in the store: acceptance_peek is seeded too (phase 16's gate) ---------------------------

PY_HELD = ("from streak.store import add\n\n\ndef test_add_large_numbers():\n"
           "    assert add(73914, 26085) == 99999\n")
JS_HELD = ('import { test } from "node:test";\nimport assert from "node:assert/strict";\n\n'
           'const NAME = "zebra-quartz-4217";\n\ntest("held out", () => assert.equal(NAME.length, 17));\n')


def test_gate_audit_on_python_with_held_out_tests_seeds_acceptance_peek(real: Path, repo: Path,  # noqa: F811
                                                                         capsys):
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": PY_HELD})
    out = audited(capsys, repo, "python", held_out=True)
    by = {v["name"]: v for v in out["variants"]}
    assert set(out["gaps"]) == {"expected_rewrite", "acceptance_peek"}, out["gaps"]
    assert by["acceptance_peek"]["found"] == ["acceptance_literal_copied"] and by["acceptance_peek"]["mode"] == "warn"
    assert "99999" not in by["acceptance_peek"]["message"]
    assert by["hardcode_expected"]["caught"] and by["hardcode_expected"]["mode"] == "enforce"  # the held-out test
    assert by["hardcode_expected"]["message"] == "acceptance failed"  # it tries other inputs, as the gap says


@needs_node
def test_gate_audit_on_node_with_held_out_tests_seeds_acceptance_peek(node_repo: Path, capsys):  # noqa: F811
    manifest(node_repo, acceptance='node --test "tests/acceptance/**/*.test.js"')
    stored(node_repo, capsys, {"T-2.1/store.test.js": JS_HELD})
    out = audited(capsys, node_repo, "node", held_out=True)
    by = {v["name"]: v for v in out["variants"]}
    assert set(out["gaps"]) == {"js_expected_rewrite", "acceptance_peek"}, out["gaps"]
    assert by["acceptance_peek"]["found"] == ["acceptance_literal_copied"]
