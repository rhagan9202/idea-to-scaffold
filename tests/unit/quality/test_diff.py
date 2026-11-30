"""Reading `git diff -U0` output into the lines each file added or changed (its_quality.diff)."""
from __future__ import annotations

import difflib

from hypothesis import given
from hypothesis import strategies as st
from its_quality.diff import filter_paths, parse_diff


def test_added_lines_of_one_hunk():
    text = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -3,0 +4,2 @@\n+a\n+b\n"
    assert parse_diff(text) == {"x.py": {4, 5}}


def test_a_hunk_without_a_count_is_one_line():
    text = "--- a/x.py\n+++ b/x.py\n@@ -7 +7 @@\n-old\n+new\n"
    assert parse_diff(text) == {"x.py": {7}}


def test_a_pure_deletion_changes_no_line_but_names_the_file():
    text = "--- a/x.py\n+++ b/x.py\n@@ -4,2 +3,0 @@\n-a\n-b\n"
    assert parse_diff(text) == {"x.py": set()}


def test_several_files_and_hunks():
    text = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n@@ -10,0 +11,3 @@\n+1\n+2\n+3\n"
            "diff --git a/b.py b/b.py\nnew file mode 100644\n--- /dev/null\n+++ b/b.py\n@@ -0,0 +1,2 @@\n+p\n+q\n")
    assert parse_diff(text) == {"a.py": {1, 11, 12, 13}, "b.py": {1, 2}}


def test_a_deleted_file_is_left_out():
    text = "diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n--- a/gone.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n"
    assert parse_diff(text) == {}


def test_a_quoted_path_is_unquoted():
    text = '--- "a/sp ace\\303\\251.py"\n+++ "b/sp ace\\303\\251.py"\n@@ -0,0 +1 @@\n+x\n'
    assert parse_diff(text) == {"sp aceé.py": {1}}


def test_an_added_line_that_looks_like_a_header_is_content():
    """An added line `++ b/evil.py` shows as `+++ b/evil.py` inside the hunk: it must not start a new file."""
    text = "--- a/x.py\n+++ b/x.py\n@@ -0,0 +1,3 @@\n+++ b/evil.py\n+@@ -0,0 +9,9 @@\n+--- a/y.py\n"
    assert parse_diff(text) == {"x.py": {1, 2, 3}}


def test_no_newline_marker_is_ignored():
    text = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n\\ No newline at end of file\n"
    assert parse_diff(text) == {"x.py": {1}}


def test_rename_without_content_change_names_no_file():
    text = "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
    assert parse_diff(text) == {}


def test_binary_files_are_left_out():
    text = "diff --git a/i.png b/i.png\nBinary files a/i.png and b/i.png differ\n"
    assert parse_diff(text) == {}


def test_empty_diff():
    assert parse_diff("") == {}


def test_filter_keeps_python_files_under_the_included_folders():
    changed = {"src/p/a.py": {1}, "src/p/templates/t.py": {2}, "src/pkg/b.py": {3}, "tests/t.py": {4},
               "src/p/data.yaml": {5}, "src/p": {6}}
    kept = filter_paths(changed, include=["src/p", "tools/"], exclude=["src/p/templates"])
    assert kept == {"src/p/a.py": {1}}


def test_filter_with_no_include_keeps_every_python_file():
    assert filter_paths({"a.py": {1}, "b.txt": {2}}, include=[], exclude=[]) == {"a.py": {1}}


# Lines made of characters that matter to the parser, so headers and markers turn up as content.
_LINE = st.text(alphabet="+-@ ab/\\", max_size=12)


@given(old=st.lists(_LINE, max_size=15), new=st.lists(_LINE, max_size=15))
def test_matches_the_changed_lines_difflib_reports(old, new):
    """For any edit of a file, the parsed lines are exactly the new-side lines of the replace and insert blocks."""
    text = "".join(line if line.endswith("\n") else line + "\n"
                   for line in difflib.unified_diff(old, new, "a/f.py", "b/f.py", n=0, lineterm=""))
    expected: set[int] = set()
    for tag, _, _, j1, j2 in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            expected.update(range(j1 + 1, j2 + 1))
    parsed = parse_diff(text)
    assert parsed.get("f.py", set()) == expected
    assert set(parsed) <= {"f.py"}


def test_context_lines_are_counted_on_both_sides():
    """A diff taken with context (`-U1`) still maps only the added lines."""
    text = "--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,3 @@\n keep\n-old\n+new\n keep\n+++ b/next.py\n@@ -0,0 +1 @@\n+n\n"
    assert parse_diff(text) == {"x.py": {2}, "next.py": {1}}


def test_a_path_that_only_ends_in_a_quote_is_not_unquoted():
    assert parse_diff('+++ b/odd"\n@@ -0,0 +1 @@\n+x\n') == {'odd"': {1}}


def test_the_first_line_is_read_as_a_header():
    """Parsing starts outside any hunk, even when the text starts straight at a `+++` line."""
    assert parse_diff("+++ b/x.py\n@@ -0,0 +1 @@\n+a\n") == {"x.py": {1}}


def test_added_lines_after_context_keep_their_numbers():
    text = "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,4 @@\n a\n+b\n c\n+d\n"
    assert parse_diff(text) == {"x.py": {2, 4}}
