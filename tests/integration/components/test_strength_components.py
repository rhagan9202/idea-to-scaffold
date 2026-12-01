"""The test-strength check with components: a changed file is mutated against its own component's tests (R4)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from idea_to_scaffold import mutation

from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_loop import manifest
from ...test_parallel import git, set_field
from .test_red_on_parent_components import APP, RUN, _branch, _gate, _mono, set_command

CODE = "def value():\n    return 2\n\n\ndef big(a):\n    return a >= 10\n"
HEAD = "from app import big, value\n\n\ndef test_value():\n    assert value() == 2\n"
STRONG = HEAD + "\n\ndef test_big():\n    assert big(10) is True and big(9) is False and big(11) is True\n"
WEAK = HEAD + "\n\ndef test_big():\n    assert big(50) is True\n"  # never near 10, and never False
API, WEB = "apps/api/app.py", "apps/web/app.py"
API_TEST, WEB_TEST = "apps/api/tests/test_app.py", "apps/web/tests/test_app.py"
TOOL = "def double(a):\n    return a * 2\n"


def _warned(repo: Path, **kwargs) -> Path:  # noqa: F811
    manifest(repo, mutation="warn")
    return _mono(repo, **kwargs)


def _weak(out: dict) -> list[dict]:
    return [w for w in out["warnings"] if w["kind"] == "weak_tests"]


def test_r4_a_components_code_is_mutated_against_its_own_tests(repo, capsys):  # noqa: F811
    _warned(repo)
    _branch(repo, {API: CODE, API_TEST: STRONG})
    code, out = _gate(capsys, repo)
    strength = out["strength"]
    # The top-level test command passes whatever the code is: only api's own tests can catch these.
    assert code == 0 and strength["command"] == RUN and strength["mutants"] == strength["ran"] >= 5, out
    assert (strength["killed"], strength["survived"]) == (strength["ran"], 0) and not _weak(out)
    assert "not_run" not in strength and strength["timed_out"] is False and strength["score"] == 1.0
    assert (repo / API).read_text() == CODE  # every mutant was put back


def test_r4_a_components_weak_tests_get_the_note(repo, capsys):  # noqa: F811
    _warned(repo)
    _branch(repo, {API: CODE, API_TEST: WEAK})
    code, out = _gate(capsys, repo)
    note, = _weak(out)
    assert code == 0 and 0 < out["strength"]["survived"] < out["strength"]["ran"], out
    assert {s["file"] for s in note["survivors"]} == {API} and {s["line"] for s in note["survivors"]} == {6}
    assert f"still pass {RUN}" in note["message"]


def test_r4_each_components_code_is_tried_against_that_components_tests(repo, capsys):  # noqa: F811
    _warned(repo)
    _branch(repo, {API: CODE, API_TEST: WEAK, WEB: CODE, WEB_TEST: STRONG})
    code, out = _gate(capsys, repo)
    note, = _weak(out)
    assert {s["file"] for s in note["survivors"]} == {API}  # web's tests caught every change to web's code
    assert out["strength"]["killed"] > out["strength"]["survived"] > 0


def test_r4_code_outside_the_components_is_tried_against_the_top_level_tests(repo, capsys):  # noqa: F811
    top = py("import pathlib; ns = {}; exec(pathlib.Path('tools/double.py').read_text(), ns); "
             "assert ns['double'](3) == 6")
    (repo / "tools").mkdir()
    (repo / "tools/double.py").write_text("def double(a):\n    return a + a\n")
    _warned(repo, root_test=top)
    set_field(repo, "T-2.1", "Touches", "`apps/**`, `tools/**`")
    _branch(repo, {API: CODE, API_TEST: STRONG, "tools/double.py": TOOL})
    code, out = _gate(capsys, repo)
    strength = out["strength"]
    assert code == 0 and strength["command"] == f"{RUN}, {top}" and strength["survived"] == 0, out
    assert strength["ran"] == strength["mutants"] >= 7


def test_r4_code_no_command_tests_is_not_mutated_and_is_named(repo, capsys):  # noqa: F811
    (repo / "tools").mkdir()
    (repo / "tools/double.py").write_text("def double(a):\n    return a + a\n")
    _warned(repo, root_test="true")
    set_field(repo, "T-2.1", "Touches", "`apps/**`, `tools/**`")
    _branch(repo, {API: CODE, API_TEST: STRONG, "tools/double.py": TOOL})
    code, out = _gate(capsys, repo)
    strength = out["strength"]
    assert code == 0 and strength["not_run"] == ["tools/double.py"] and strength["command"] == RUN, out
    assert strength["survived"] == 0 and strength["ran"] == strength["mutants"] >= 5


def test_r4_only_code_no_command_tests_means_no_strength_result(repo, capsys):  # noqa: F811
    (repo / "tools").mkdir()
    (repo / "tools/double.py").write_text("def double(a):\n    return a + a\n")
    _warned(repo, root_test="true")
    set_field(repo, "T-2.1", "Touches", "`apps/**`, `tools/**`")
    _branch(repo, {"tools/double.py": TOOL})
    code, out = _gate(capsys, repo)
    assert code == 0 and out["strength"] is None and not _weak(out), out


def test_r4_an_items_verify_command_still_tries_every_change_from_the_root(repo, capsys):  # noqa: F811
    verify = py("import pathlib, sys; sys.exit(0 if 'return 2' in pathlib.Path('apps/api/app.py').read_text() else 1)")
    set_field(repo, "T-2.1", "Verify", f"`{verify}`")
    _warned(repo)
    _branch(repo, {API: CODE, API_TEST: STRONG})
    code, out = _gate(capsys, repo)
    strength = out["strength"]
    assert code == 0 and strength["command"] == verify and strength["survived"] > 0, out  # Verify never looks at big()


def test_r4_the_score_is_the_share_of_changes_caught_to_two_places(repo, capsys):  # noqa: F811
    _warned(repo)
    more = APP + "\n\ndef big(a):\n    return a >= 10\n"
    test = ("from app import big, value\n\n\ndef test_placeholder():\n    assert value() == 1\n\n\n"
            "def test_big():\n    assert big(50) is True\n")
    _branch(repo, {API: more, API_TEST: test})
    code, out = _gate(capsys, repo)
    strength = out["strength"]
    assert code == 0 and (strength["ran"], strength["killed"], strength["survived"]) == (3, 2, 1), out
    assert strength["score"] == 0.67 and [(s["from"], s["to"]) for s in strength["survivors"]] == [("10", "11")]


def test_r4_out_of_time_before_the_first_change_still_names_the_command(repo, capsys):  # noqa: F811
    manifest(repo, mutation="warn", mutation_timeout=0.5)
    _mono(repo)
    _branch(repo, {API: CODE, API_TEST: STRONG})
    code, out = _gate(capsys, repo)
    strength = out["strength"]
    assert code == 0 and (strength["ran"], strength["score"], strength["timed_out"]) == (0, None, True), out
    assert strength["command"] == RUN and strength["mutants"] >= 5 and not _weak(out)


def test_a_package_without_components_tries_changes_against_the_top_level_test(repo, capsys):  # noqa: F811
    top = py("import pathlib; ns = {}; exec(pathlib.Path('tools/double.py').read_text(), ns); "
             "assert ns['double'](3) == 6")
    (repo / "tools").mkdir()
    (repo / "tools/double.py").write_text("def double(a):\n    return a + a\n")
    manifest(repo, mutation="warn")
    set_command(repo, "test", top)
    set_field(repo, "T-2.1", "Touches", "`tools/**`")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "tools")
    _branch(repo, {"tools/double.py": TOOL})
    code, out = _gate(capsys, repo)
    assert code == 0 and out["strength"]["command"] == top and out["strength"]["survived"] == 0, out


def test_check_takes_its_tree_and_command_by_name(tmp_path):
    nothing = SimpleNamespace(changes=[], policy=SimpleNamespace(test_paths=[]), touches=[])
    assert mutation.check(pkg=None, inspection=nothing, here=tmp_path, verify=lambda path: None, settings=None) is None
