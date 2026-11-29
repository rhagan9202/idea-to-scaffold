"""Phase 16: the test-strength check. Land and gate try small wrong versions of the lines a branch changed and note
the ones the item's Verify doesn't catch; adopt caps how many candidates an item takes."""
from __future__ import annotations

from pathlib import Path

from idea_to_scaffold import mutation

from .test_landing import git_identity, py, remote, repo  # noqa: F401 - fixtures
from .test_loop import manifest
from .test_parallel import git, run_json
from .test_results import STORE, real  # noqa: F401 - fixtures
from .test_vendor import vendor_branch

STRONG = "def add(a, b):\n    return a + b\n"
WEAK = "def add(a, b):\n    if a > 100:\n        return 0\n    return a + b\n"  # the tests never try a > 100


def test_mutants_are_made_only_on_the_changed_lines_and_still_compile():
    before = "def add(a, b):\n    return a + b\n"
    after = before + "\n\ndef big(a):\n    return a >= 10 and not False\n"
    rows = mutation.changed_lines(before, after)
    assert rows == {3, 4, 5, 6}
    made = mutation.python_mutants("x.py", after, rows)
    assert {(m.line, m.old, m.new) for m in made} == {
        (6, "return a >= 10 and not False", "return None"), (6, ">=", "<"), (6, "10", "11"), (6, "and", "or"),
        (6, "False", "True")}
    for m in made:
        compile(m.text, "x.py", "exec")
    assert mutation.python_mutants("x.py", "def f(*args):\n    return 1\n", {1}) == []  # `/args` doesn't compile


def test_js_mutants_leave_strings_comments_and_arrows_alone():
    text = ('export function add(habits, name) {\n'
            '  if (name === "a < b" || habits.length > 2) return [...habits, name]; // x + y\n'
            '  return habits.filter((h) => h !== name);\n}\n')
    made = {(m.line, m.old, m.new) for m in mutation.js_mutants("x.js", text, {2, 3})}
    assert made == {(2, "===", "!=="), (2, "||", "&&"), (2, ">", "<="), (2, "return [...habits, name]",
                    "return undefined"), (3, "!==", "==="), (3, "return habits.filter((h) => h !== name)",
                                                             "return undefined")}


def _land(real: Path, repo: Path, code: str, capsys) -> dict:  # noqa: F811
    (real / STORE).write_text(code)
    assert run_json(capsys, "done", "T-2.1", str(real))[0] == 0
    git(real, "add", "-A")
    git(real, "commit", "-qm", "feat: add [T-2.1]")
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 0 and out["landed"], out
    return out["landed"][0]


def test_land_notes_changed_lines_the_tests_dont_check(real: Path, repo: Path, capsys):  # noqa: F811
    manifest(repo, mutation="warn")
    landed = _land(real, repo, WEAK, capsys)
    strength = landed["strength"]
    assert strength["ran"] == strength["mutants"] >= 5 and 0 < strength["killed"] < strength["ran"], strength
    weak = next(w for w in landed["warnings"] if w["kind"] == "weak_tests")
    assert weak["survived"] == strength["survived"]
    assert {(s["from"], s["to"]) for s in weak["survivors"]} >= {("100", "101"), ("return 0", "return None")}
    assert "src/streak/store.py:3 `return 0` to `return None`" in weak["message"]
    assert (repo / STORE).read_text() == WEAK  # every mutant was put back, and landed as it was


def test_strong_tests_get_no_note_and_mutation_off_runs_nothing(real: Path, repo: Path, capsys):  # noqa: F811
    manifest(repo, mutation="warn")
    landed = _land(real, repo, STRONG, capsys)
    assert landed["strength"]["survived"] == 0 and landed["strength"]["killed"] == landed["strength"]["ran"]
    assert not [w for w in landed["warnings"] if w["kind"] == "weak_tests"]


def test_mutation_is_off_unless_asked_for(real: Path, repo: Path, capsys):  # noqa: F811
    landed = _land(real, repo, WEAK, capsys)
    assert landed["strength"] is None and not [w for w in landed["warnings"] if w["kind"] == "weak_tests"]


def test_the_time_cap_stops_the_check(real: Path, repo: Path, capsys):  # noqa: F811
    manifest(repo, mutation="warn", mutation_timeout=0.5)
    landed = _land(real, repo, WEAK, capsys)
    assert landed["strength"] is None or landed["strength"]["timed_out"], landed["strength"]


def test_a_winner_among_several_candidates_always_gets_the_strength_check(repo: Path, remote: Path,  # noqa: F811
                                                                         tmp_path: Path, capsys):
    from .test_parallel import set_field
    from .test_results import MAIN_TEST, PYTEST, TEST, commit
    (repo / STORE).write_text("def add(a, b):\n    raise NotImplementedError\n")
    (repo / TEST).write_text(MAIN_TEST)
    commit(repo, "store stub and its test")
    set_field(repo, "T-2.1", "Verify", f"`{PYTEST}`")
    git(repo, "push", "-q", "origin", "main")
    vendor_branch(remote, tmp_path, "claude/store", {STORE: "def add(a, b):\n    return a - b\n"})
    vendor_branch(remote, tmp_path, "codex/store", {STORE: WEAK})
    for branch in ("claude/store", "codex/store"):
        assert run_json(capsys, "adopt", branch, "T-2.1", str(repo))[0] == 0
    code, out = run_json(capsys, "land", "--dir", str(repo))
    landed = out["landed"][0]
    assert code == 0 and landed["branch"] == "codex/store", out
    assert landed["strength"] and landed["strength"]["survived"] > 0  # though gate.mutation is off


def test_adopt_takes_at_most_max_candidates_branches(repo: Path, remote: Path, tmp_path: Path,  # noqa: F811
                                                     capsys):
    manifest(repo, max_candidates=2)
    git(repo, "push", "-q", "origin", "main")
    for name in ("claude/a", "codex/b", "copilot/c"):
        vendor_branch(remote, tmp_path, name, {STORE: STRONG})
    assert run_json(capsys, "adopt", "claude/a", "T-2.1", str(repo))[0] == 0
    assert run_json(capsys, "adopt", "codex/b", "T-2.1", str(repo))[0] == 0
    assert run_json(capsys, "adopt", "claude/a", "T-2.1", str(repo))[0] == 0  # the same branch again is fine
    code, out = run_json(capsys, "adopt", "copilot/c", "T-2.1", str(repo))
    assert code == 1 and out["error"]["code"] == "too_many_candidates", out
    assert out["error"]["candidates"] == ["claude/a", "codex/b"] and out["error"]["max_candidates"] == 2


def test_new_scaffolds_turn_the_strength_check_on(repo: Path):  # noqa: F811
    from idea_to_scaffold import gate
    from idea_to_scaffold.package import Package
    text = (repo / "docs/planning/package.yaml").read_text()
    assert "  mutation: off\n" in text  # the fixture turned it off; a scaffold writes warn
    from idea_to_scaffold.scaffold import gate_block
    assert "  mutation: warn\n  mutation_timeout: 120\n" in gate_block(Package.load(repo))
    policy = gate.Policy.of({"gate": {"mutation": "warn", "mutation_timeout": 30, "max_candidates": 2}}, "x")
    assert (policy.mutation, policy.mutation_timeout, policy.max_candidates) == ("warn", 30.0, 2)
    assert gate.Policy.of({}, "x").mutation == "off" and gate.Policy.of({}, "x").max_candidates == 3
    assert Package.load(repo)


def test_land_and_gate_print_the_strength_result(capsys):
    from argparse import Namespace

    from idea_to_scaffold.cli import render
    from idea_to_scaffold.service import Outcome
    strength = {"command": "pytest", "mutants": 6, "ran": 4, "killed": 3, "survived": 1, "score": 0.75,
                "survivors": [], "timed_out": True}
    note = {"kind": "weak_tests", "message": "1 of 4 small changes ..."}
    render.land(Outcome({"landed": [{"id": "T-2.1", "branch": "b", "strength": strength, "warnings": [note]}],
                         "skipped": [], "pushed": False, "released": [], "base": "main", "proposals": []}),
                Namespace())
    text = capsys.readouterr().out
    assert "test strength: pytest caught 3 of 4 small changes to the changed lines, 4 of 6 run" in text
    assert "warning: weak_tests: 1 of 4 small changes" in text
