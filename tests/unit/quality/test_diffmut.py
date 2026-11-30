"""Mutation testing on the changed lines (its_quality.diffmut), with fakes in place of the file system and pytest."""
from __future__ import annotations

import dataclasses
import os

import pytest
from hypothesis import given
from hypothesis import strategies as st
from its_quality.diffmut import Outcome, Slot, allowances, execute, execute_parallel, import_roots, plan, render

from idea_to_scaffold.mutation import Mutant

CODE = "def less(a, b):\n    return a < b\n\n\ndef one():\n    return 1\n"


def test_mutants_are_made_only_on_changed_lines():
    made = plan({"m.py": {2}}, {"m.py": CODE}.__getitem__)
    assert made.errors == []
    assert {m.line for m in made.mutants} == {2}
    assert {(m.old, m.new) for m in made.mutants} >= {("<", ">="), ("return a < b", "return None")}


def test_every_changed_file_is_mutated():
    made = plan({"m.py": {2}, "n.py": {6}}, {"m.py": CODE, "n.py": CODE}.__getitem__)
    assert {m.path for m in made.mutants} == {"m.py", "n.py"}


def test_a_line_marked_with_a_reason_is_skipped_and_listed():
    text = CODE.replace("return a < b", "return a < b  # mutation: ok, <= would also pass: ties never reach here")
    made = plan({"m.py": {2}}, {"m.py": text}.__getitem__)
    assert made.mutants == []
    assert made.skipped == [("m.py", 2, "<= would also pass: ties never reach here")]


def test_a_mark_without_a_reason_is_an_error():
    text = CODE.replace("return a < b", "return a < b  # mutation: ok")
    made = plan({"m.py": {2}}, {"m.py": text}.__getitem__)
    assert made.errors == ["m.py:2: `# mutation: ok` needs a reason after it"]


def test_a_mark_inside_a_string_does_not_count():
    text = 'def f(a):\n    return a == "# mutation: ok because"\n'
    made = plan({"m.py": {2}}, {"m.py": text}.__getitem__)
    assert made.skipped == [] and made.mutants


def test_a_mark_on_an_unchanged_line_does_nothing():
    text = CODE.replace("return 1", "return 1  # mutation: ok, a constant")
    made = plan({"m.py": {2}}, {"m.py": text}.__getitem__)
    assert made.skipped == [] and {m.line for m in made.mutants} == {2}


def test_allowances_reads_reasons_after_several_separators():
    text = "a = 1  # mutation: ok - one\nb = 2  #mutation:ok: two\nc = 3  # mutation: ok\n"
    found = allowances(text)
    assert found.reasons == {1: "one", 2: "two"}
    assert found.bare == [3]


def test_a_file_that_does_not_tokenize_is_an_error():
    made = plan({"m.py": {1}}, {"m.py": "def (\n"}.__getitem__)
    assert made.mutants == [] and made.errors and "m.py" in made.errors[0]


def _mutant(path="m.py", line=2, old="<", new=">="):
    return Mutant(path, line, old, new, f"mutated {path} {line} {new}")


def test_a_mutant_the_tests_pass_on_survives():
    writes: list[tuple[str, str]] = []
    out = execute([_mutant()], originals={"m.py": "orig"}, write=lambda p, t: writes.append((p, t)),
                  test=lambda: "passed")
    assert [o.survived for o in out] == [True]
    assert writes == [("m.py", "mutated m.py 2 >="), ("m.py", "orig")]


def test_failing_and_timed_out_tests_kill_the_mutant():
    verdicts = iter(["failed", "timeout"])
    out = execute([_mutant(), _mutant(new=">")], originals={"m.py": "orig"}, write=lambda p, t: None,
                  test=lambda: next(verdicts))
    assert [o.survived for o in out] == [False, False]
    assert [o.verdict for o in out] == ["failed", "timeout"]


def test_the_original_is_restored_when_the_test_run_raises():
    writes: list[tuple[str, str]] = []

    def boom() -> str:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        execute([_mutant()], originals={"m.py": "orig"}, write=lambda p, t: writes.append((p, t)), test=boom)
    assert writes[-1] == ("m.py", "orig")


def test_progress_is_reported_per_mutant():
    seen = []
    execute([_mutant(), _mutant(line=3)], originals={"m.py": "o"}, write=lambda p, t: None, test=lambda: "failed",
            progress=lambda i, n, o: seen.append((i, n, o.mutant.line)))
    assert seen == [(1, 2, 2), (2, 2, 3)]


@given(st.lists(st.tuples(st.sampled_from(["a.py", "b.py"]), st.sampled_from(["passed", "failed", "timeout"])),
                max_size=12))
def test_every_file_ends_as_it_started(runs):
    files: dict[str, str] = {"a.py": "A", "b.py": "B"}
    originals = dict(files)
    verdicts = iter([v for _, v in runs])
    mutants = [_mutant(path=p, line=i + 1) for i, (p, _) in enumerate(runs)]
    out = execute(mutants, originals=originals, write=files.__setitem__, test=lambda: next(verdicts))
    assert files == originals
    assert [o.survived for o in out] == [v == "passed" for _, v in runs]


def test_render_lists_survivors_skips_and_the_score():
    made = plan({"m.py": {2, 6}}, {"m.py": CODE.replace("return 1", "return 1  # mutation: ok, constant")}.__getitem__)
    outcomes = execute(made.mutants, originals={"m.py": CODE}, write=lambda p, t: None,
                       test=iter(["passed"] + ["failed"] * 20).__next__)
    text = render(made, outcomes)
    first = made.mutants[0]
    assert f"m.py:{first.line}: {first.old} -> {first.new}" in text
    assert "m.py:6 skipped: constant" in text
    assert f"{len(outcomes) - 1} of {len(outcomes)} killed" in text
    assert "FAIL" in text


def test_render_with_nothing_to_mutate_passes():
    made = plan({}, {}.__getitem__)
    assert "PASS" in render(made, []) and "no mutants" in render(made, [])


def test_ordinary_comments_are_not_marks():
    found = allowances("a = 1  # a note\nb = 2  # mutation testing is fine here\n")
    assert found.reasons == {} and found.bare == []


def test_execute_takes_its_settings_by_keyword_only():
    with pytest.raises(TypeError):
        execute([], {}, lambda p, t: None, lambda: "failed")  # type: ignore[misc]
    with pytest.raises(TypeError):
        execute_parallel([], {}, [])  # type: ignore[misc]


def test_results_are_frozen():
    outcome = Outcome(_mutant(), "failed")
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.verdict = "passed"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        allowances("a = 1\n").bare = []  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        Slot(lambda p, t: None, lambda: "failed").test = lambda: "passed"  # type: ignore[misc]


def _slot(files: dict[str, str], verdicts: dict[int, str], used: list[int], tag: int) -> Slot:
    def test() -> str:
        line = int(files["m.py"].split()[2])  # the mutant's line, from _mutant's text
        used.append(tag)
        return verdicts[line]
    return Slot(files.__setitem__, test)  # type: ignore[arg-type]


def test_parallel_outcomes_keep_the_mutants_order_and_every_copy_ends_as_it_started():
    verdicts = {line: ("passed" if line % 3 == 0 else "failed") for line in range(1, 13)}
    copies = [{"m.py": "orig"} for _ in range(3)]
    used: list[int] = []
    seen: list[int] = []
    mutants = [_mutant(line=line) for line in range(1, 13)]
    out = execute_parallel(mutants, originals={"m.py": "orig"},
                           slots=[_slot(c, verdicts, used, i) for i, c in enumerate(copies)],
                           progress=lambda i, n, o: seen.append(i))
    assert [o.mutant.line for o in out] == list(range(1, 13))
    assert [o.survived for o in out] == [line % 3 == 0 for line in range(1, 13)]
    assert copies == [{"m.py": "orig"}] * 3
    assert sorted(seen) == list(range(1, 13)) and len(used) == 12


def test_parallel_with_one_slot_runs_everything_there():
    files = {"m.py": "orig"}
    used: list[int] = []
    out = execute_parallel([_mutant(line=1), _mutant(line=2)], originals={"m.py": "orig"},
                           slots=[_slot(files, {1: "failed", 2: "passed"}, used, 0)])
    assert [o.survived for o in out] == [False, True] and used == [0, 0]


def test_import_roots_puts_a_package_parent_or_a_plain_folder_on_the_path():
    packages = {"src/p", "tools/q", "pkg"}
    roots, names = import_roots(["src/p/", "tools/q", "scripts", "pkg", "src/p"], packages.__contains__)
    assert roots == ["src", "tools", "scripts", "."]
    assert names == ["p", "q", "pkg", "p"]


def test_copies_import_from_their_own_roots_ahead_of_any_existing_path(monkeypatch, tmp_path):
    from its_quality.diffmut import _env

    monkeypatch.setenv("PYTHONPATH", "/elsewhere")
    env = _env(tmp_path, ["src", "."])
    assert env["PYTHONPATH"].split(os.pathsep) == [str(tmp_path / "src"), str(tmp_path / "."), "/elsewhere"]
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    monkeypatch.delenv("PYTHONPATH")
    assert _env(tmp_path, ["src"])["PYTHONPATH"] == str(tmp_path / "src")


def test_parallel_needs_a_slot():
    with pytest.raises(ValueError, match="at least one slot"):
        execute_parallel([_mutant()], originals={"m.py": "o"}, slots=[])


def test_one_job_per_cpu_by_default(monkeypatch):
    from its_quality.diffmut import default_jobs

    monkeypatch.setattr(os, "cpu_count", lambda: 6)
    assert default_jobs() == 6
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert default_jobs() == 1


def test_jobs_must_be_positive():
    import argparse

    from its_quality.diffmut import _positive

    assert _positive("1") == 1 and _positive("8") == 8
    with pytest.raises(argparse.ArgumentTypeError, match="1 or more, not 0"):
        _positive("0")
