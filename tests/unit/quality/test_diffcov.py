"""Scoring a coverage report on the changed lines only (its_quality.diffcov)."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from its_quality.diffcov import evaluate, render, score_file


def _file(executed=(), missing=(), hit=(), missed=()):
    return {"executed_lines": list(executed), "missing_lines": list(missing),
            "executed_branches": [list(a) for a in hit], "missing_branches": [list(a) for a in missed]}


def test_every_changed_line_run_scores_100():
    s = score_file("a.py", _file(executed=[1, 2, 3]), {1, 2})
    assert (s.statements, s.covered_statements, s.percent) == (2, 2, 100.0)


def test_a_missing_changed_line_counts_against_the_score():
    s = score_file("a.py", _file(executed=[1], missing=[2]), {1, 2})
    assert (s.statements, s.covered_statements, s.missing_lines) == (2, 1, (2,))
    assert s.percent == 50.0


def test_a_missing_line_outside_the_change_is_ignored():
    s = score_file("a.py", _file(executed=[1], missing=[9]), {1})
    assert s.percent == 100.0 and s.missing_lines == ()


def test_a_branch_from_a_changed_line_that_never_ran_counts():
    s = score_file("a.py", _file(executed=[4, 5], hit=[(4, 5)], missed=[(4, -1)]), {4})
    assert (s.branches, s.covered_branches, s.missing_branches) == (2, 1, ((4, -1),))
    assert s.percent == pytest.approx(200 / 3)


def test_branches_from_unchanged_lines_are_ignored():
    s = score_file("a.py", _file(executed=[4, 5], hit=[(4, 5)], missed=[(4, 7)]), {5})
    assert (s.branches, s.percent) == (0, 100.0)


def test_changed_lines_that_are_not_code_are_ignored():
    s = score_file("a.py", _file(executed=[3]), {1, 2})
    assert (s.statements, s.branches, s.percent) == (0, 0, 100.0)


def test_nothing_measurable_passes():
    result = evaluate({"files": {"a.py": _file(executed=[1])}}, {"a.py": {5}})
    assert result.percent == 100.0 and result.passed(95)


def test_a_changed_file_missing_from_the_report_fails():
    result = evaluate({"files": {}}, {"src/new.py": {1}})
    assert result.unmeasured == ["src/new.py"]
    assert not result.passed(0)


def test_a_changed_file_with_no_changed_lines_is_not_unmeasured():
    """A file whose change only deleted lines has nothing to measure, whether or not the report holds it."""
    assert evaluate({"files": {}}, {"src/a.py": set()}).unmeasured == []


def test_totals_add_up_across_files():
    report = {"files": {"a.py": _file(executed=[1], missing=[2]), "b.py": _file(executed=[1, 2, 3], missing=[4])}}
    result = evaluate(report, {"a.py": {1, 2}, "b.py": {1, 2, 3, 4}})
    assert result.percent == pytest.approx(400 / 6)
    assert not result.passed(95) and result.passed(60)


def test_report_paths_with_backslashes_match():
    report = {"files": {"src\\p\\a.py": _file(executed=[1])}}
    assert evaluate(report, {"src/p/a.py": {1}}).unmeasured == []


def test_the_floor_is_inclusive():
    result = evaluate({"files": {"a.py": _file(executed=list(range(1, 20)), missing=[20])}}, {"a.py": set(range(1, 21))})
    assert result.percent == 95.0 and result.passed(95)


def test_render_names_what_is_missing():
    report = {"files": {"a.py": _file(executed=[1, 4], missing=[2], hit=[(4, 5)], missed=[(4, -1)])}}
    text = render(evaluate(report, {"a.py": {1, 2, 4}, "gone.py": {1}}), 95)
    assert "a.py" in text and "lines 2" in text and "4->exit" in text
    assert "gone.py" in text and "not in the coverage report" in text
    assert "FAIL" in text


def test_render_says_pass():
    text = render(evaluate({"files": {"a.py": _file(executed=[1])}}, {"a.py": {1}}), 95)
    assert "PASS" in text and "100.0%" in text


_lines = st.sets(st.integers(1, 40), max_size=40)


@st.composite
def _report(draw):
    statements = draw(_lines)
    executed = draw(st.sets(st.sampled_from(sorted(statements)))) if statements else set()
    arcs = draw(st.sets(st.tuples(st.sampled_from(sorted(statements)), st.integers(-1, 40)), max_size=20)) \
        if statements else set()
    hit = draw(st.sets(st.sampled_from(sorted(arcs)))) if arcs else set()
    return _file(executed=sorted(executed), missing=sorted(statements - executed), hit=sorted(hit),
                 missed=sorted(arcs - hit))


@given(report=_report(), changed=_lines)
def test_the_score_is_a_percentage(report, changed):
    assert 0.0 <= score_file("a.py", report, changed).percent <= 100.0


@given(report=_report())
def test_a_whole_file_change_scores_like_coverage_itself(report):
    """With every line changed, the score is coverage.py's own formula for the file."""
    total = len(report["executed_lines"]) + len(report["missing_lines"]) \
        + len(report["executed_branches"]) + len(report["missing_branches"])
    hit = len(report["executed_lines"]) + len(report["executed_branches"])
    expected = 100.0 if total == 0 else hit / total * 100
    assert score_file("a.py", report, set(range(1, 41))).percent == pytest.approx(expected)


@given(report=_report(), changed=_lines, extra=_lines)
def test_covering_more_never_lowers_the_score(report, changed, extra):
    """Moving changed lines from missing to executed can only raise the score."""
    better = dict(report)
    moved = set(report["missing_lines"]) & extra
    better["executed_lines"] = sorted(set(report["executed_lines"]) | moved)
    better["missing_lines"] = sorted(set(report["missing_lines"]) - moved)
    assert score_file("a.py", better, changed).percent >= score_file("a.py", report, changed).percent


def test_render_joins_runs_of_missing_lines():
    report = {"files": {"a.py": _file(missing=[2, 3, 4, 7, 9, 10])}}
    assert "lines 2-4, 7, 9-10 never ran" in render(evaluate(report, {"a.py": set(range(1, 11))}), 95)


def test_scores_are_frozen():
    import dataclasses

    with pytest.raises(dataclasses.FrozenInstanceError):
        score_file("a.py", _file(executed=[1]), {1}).statements = 9  # type: ignore[misc]
