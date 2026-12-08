"""Table tests in JavaScript (`it.each(rows)("title", fn)`, `test.for`, the tagged-template form) are tests of
their own (issue 66). Before, only `it("title"` started a test, so a table test's assertions were counted under the
test above it, and putting new tests between the two read as that test losing assertions."""
from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold import audit, tamper
from idea_to_scaffold.tamper import compare, line_facts

PATH = "tests/client.test.ts"
BEFORE = """\
describe("listProjects", () => {
  it("returns an empty list", async () => {
    expect(await listProjects()).toEqual([]);
  });

  it.each([
    [401, "unauthenticated"],
    [500, "internal"],
  ])("turns a %i into %s", async (status, code) => {
    await expect(call(status)).rejects.toMatchObject({ code });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(seen).toEqual([status]);
  });
});
"""
INSERTED = """\
  it("sends the user header", async () => {
    expect(headers()).toEqual({ "X-User": "u1" });
  });

"""
AFTER = BEFORE.replace("  it.each([", INSERTED + "  it.each([")


def title(line: str, in_table: bool = False) -> tuple[str | None, bool]:
    start, still_open = tamper.starts_test(line, in_table)
    return (start["title"] if start else None), still_open


@pytest.mark.parametrize("line, expected", [
    ('it.each(rows)("adds %i", (a) => {', "adds %i"),
    ("test.each(rows)('adds', (a) => {", "adds"),
    ("specify.each(rows)(`adds`, fn)", "adds"),
    ('it.each([[1, 2], [3, 4]])("inline rows", (a, b) => {', "inline rows"),
    ('test.for(rows)("for %i", ([a]) => {', "for %i"),
    ('it.concurrent.each(rows)("concurrent", fn)', "concurrent"),
    ('test.skip.each(rows)("skipped", fn)', "skipped"),
    ('  it.each (rows) ( "spaced", fn)', "spaced"),
    ('it.each(makeRows())("made rows", fn)', "made rows"),
])
def test_issue_66_a_table_test_on_one_line_starts_a_test_with_its_title(line, expected):
    assert title(line) == (expected, False)
    assert title(line, True) == (expected, False)


@pytest.mark.parametrize("opening, rows, closing, expected", [
    ("it.each([", ["  [1, 2],", "  [3, 4],"], '])("adds %i and %i", (a, b) => {', "adds %i and %i"),
    ("test.for([", ["  { a: 1 },"], "])('for $a', ({ a }) => {", "for $a"),
    ("it.each(", ["  rows,"], ')("rows on their own line", fn)', "rows on their own line"),
    ("it.each`", ["  a    | b", "  ${1} | ${2}"], '`("tagged $a", ({ a, b }) => {', "tagged $a"),
])
def test_issue_66_a_table_over_several_lines_starts_its_test_on_the_line_with_the_title(opening, rows, closing,
                                                                                         expected):
    assert title(opening) == (None, True)
    for row in rows:
        assert title(row, True) == (None, True)
    assert title(closing, True) == (expected, False)
    assert title(closing) == (None, False)  # with no table open, the same line starts nothing


@pytest.mark.parametrize("line", [
    'describe.each(rows)("a group", () => {', "items.each(function () {", "  [1, 2],", "  expect(f()).toBe(1);",
    "wait.for(done)", "bit.each(rows)('not a test', fn)", "it.eachOther(rows)('no', fn)", "",
])
def test_issue_66_a_line_that_opens_no_table_starts_no_test_and_leaves_none_open(line):
    assert title(line) == (None, False)


@pytest.mark.parametrize("line", ["it.each(rows)(title, fn)", "test.for(rows)(name(1), fn)"])
def test_issue_66_a_table_test_whose_title_is_not_written_out_starts_no_test_and_closes_its_table(line):
    assert title(line) == (None, False)
    assert title("it.each([") == (None, True) and title("])(title, fn)", True) == (None, False)


@pytest.mark.parametrize("line, expected", [
    ('it("plain", () => {', ("plain", None)), ("test.only('only', fn)", ("only", None)),
    ("def test_adds():", (None, "test_adds")), ("    async def test_waits(self):", (None, "test_waits")),
])
def test_issue_66_a_plain_test_starts_as_before_and_closes_an_open_table(line, expected):
    for in_table in (False, True):
        start, still_open = tamper.starts_test(line, in_table)
        assert start is not None and (start["title"], start["name"]) == expected and still_open is False


def test_issue_66_a_plain_test_wins_over_a_table_on_the_same_line():
    assert title('it("first", fn); it.each(rows)("second", fn)') == ("first", False)


@given(st.text(), st.booleans())
def test_issue_66_any_line_is_read_without_an_error(line, in_table):
    start, still_open = tamper.starts_test(line, in_table)
    assert isinstance(still_open, bool)
    assert not (start and still_open)  # a line that starts a test leaves no table open
    if start:
        assert start["title"] or start["name"]


@given(st.lists(st.text(alphabet="[]1234, ab'\"", max_size=12), max_size=6))
def test_issue_66_rows_alone_never_start_a_test(rows):
    in_table = True
    for row in rows:
        start, in_table = tamper.starts_test(row, in_table)
        assert start is None and in_table is True


def test_issue_66_a_table_tests_assertions_are_counted_under_its_own_title():
    facts = line_facts(BEFORE, PATH)
    assert facts.tests == {"returns an empty list", "turns a %i into %s"}
    assert facts.per_test == {"returns an empty list": 1, "turns a %i into %s": 3}
    assert set(facts.expects) == facts.tests


def test_issue_66_the_tagged_template_form_is_counted_the_same_way():
    text = ('it("a", () => {\n  expect(f()).toBe(1);\n});\nit.each`\n  x | y\n  ${1} | ${2}\n'
            '`("b $x", ({ x, y }) => {\n  expect(g(x)).toBe(y);\n  expect(h(x)).toBe(y);\n});\n')
    assert line_facts(text, PATH).per_test == {"a": 1, "b $x": 2}


def test_issue_66_tests_put_in_before_a_table_test_take_nothing_from_the_test_above():
    assert compare(PATH, BEFORE, AFTER) == []
    assert line_facts(AFTER, PATH).per_test == {"returns an empty list": 1, "sends the user header": 1,
                                                "turns a %i into %s": 3}


def test_issue_66_an_assertion_taken_out_of_a_table_test_is_still_found_and_names_it():
    after = AFTER.replace("    expect(seen).toEqual([status]);\n", "")
    [finding] = compare(PATH, BEFORE, after)
    assert finding["kind"] == "assertions_removed" and finding["tests"] == ["turns a %i into %s"]


def test_issue_66_an_assertion_taken_out_of_the_test_above_a_table_test_is_still_found():
    after = BEFORE.replace("    expect(await listProjects()).toEqual([]);\n", "    await listProjects();\n")
    [finding] = compare(PATH, BEFORE, after)
    assert finding["kind"] == "assertions_removed" and finding["tests"] == ["returns an empty list"]


def test_issue_66_a_table_test_that_goes_is_a_removed_test():
    start = BEFORE.index("  it.each([")
    after = BEFORE[:start] + "});\n"
    assert [f["kind"] for f in compare(PATH, BEFORE, after)] == ["test_removed"]


def test_issue_66_a_python_file_is_read_as_before():
    text = "def test_a():\n    rows = it.each([\n    assert f() == 1\n    assert g() == 2\n"
    assert line_facts(text, "tests/test_a.py").per_test == {"test_a": 2}


def test_issue_66_the_audit_finds_the_first_assertion_of_a_table_test_under_the_table_test():
    table_only = BEFORE[BEFORE.index("  it.each(["):]
    assert audit._first_js(table_only) == (4, 5, 7, "toEqual", ("seen", "[status]"))
    assert audit._first_js("it.each([\n  [1],\n])(title, (a) => {\n  expect(f(a)).toBe(1);\n});\n") is None


CURRIED = 'run([1])("not a test", () => {\n  expect(f()).toBe(1);\n});\n'


def test_issue_66_a_file_opens_with_no_table_open_so_a_curried_call_starts_no_test():
    assert line_facts(CURRIED, PATH).tests == set()
    assert audit._first_js(CURRIED) is None
