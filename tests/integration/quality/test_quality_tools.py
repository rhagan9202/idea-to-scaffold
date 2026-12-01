"""its_quality against real git and a real pytest, in throwaway repositories."""
from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from its_quality import diffcov, diffmut
from its_quality.diff import changed_lines
from its_quality.diffmut import _import_problems, _runner, copy_tree


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                    *args], cwd=repo, check=True, capture_output=True)


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _write(repo, files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _write(repo: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")


def test_changed_lines_takes_commits_edits_and_new_files_since_the_fork(tmp_path):
    repo = _repo(tmp_path, {"a.py": "one\ntwo\nthree\n", "b.py": "x\n", ".gitignore": "ignored.py\n"})
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"a.py": "one\nTWO\nthree\nfour\n"})
    _git(repo, "commit", "-qam", "edit a")
    _write(repo, {"b.py": "x\ny\n", "new.py": "1\n2\n", "ignored.py": "no\n"})  # uncommitted, untracked, ignored
    (repo / "blob.py").write_bytes(b"\xff\xfe not utf-8")  # untracked but unreadable: left out
    _git(repo, "checkout", "-q", "main")
    _write(repo, {"c.py": "main moved on\n"})
    _git(repo, "add", "c.py")
    _git(repo, "commit", "-qm", "main moves", "--", "c.py")
    _git(repo, "checkout", "-q", "work")
    assert changed_lines(repo, "main") == {"a.py": {2, 4}, "b.py": {2}, "new.py": {1, 2}}


def _coverage(repo: Path, executed: list[int], missing: list[int]) -> Path:
    report = repo / "coverage.json"
    report.write_text(json.dumps({"files": {"src/m.py": {"executed_lines": executed, "missing_lines": missing,
                                                         "executed_branches": [], "missing_branches": []}}}))
    return report


def test_diffcov_passes_and_fails_on_the_floor(tmp_path, capsys):
    repo = _repo(tmp_path, {"src/m.py": "a = 1\n"})
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"src/m.py": "a = 1\nb = 2\nc = 3\n", "other/skip.py": "z = 0\n"})
    args = ["--repo", str(repo), "--base", "main", "--include", "src"]
    assert diffcov.main([*args, "--report", str(_coverage(repo, [1, 2, 3], []))]) == 0
    assert "PASS" in capsys.readouterr().out
    assert diffcov.main([*args, "--report", str(_coverage(repo, [1, 2], [3]))]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "lines 3 never ran" in out and "other/skip.py" not in out


def test_diffcov_reports_an_unreadable_report(tmp_path, capsys):
    repo = _repo(tmp_path, {"m.py": "a = 1\n"})
    assert diffcov.main(["--repo", str(repo), "--base", "main", "--report", str(repo / "nope.json")]) == 2
    assert "can't read" in capsys.readouterr().err


CALC = "def less(a, b):\n    return a < b\n"
SETUP = {"pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["."]\n', "pkg/__init__.py": "",
         "pkg/calc.py": "", "tests/test_calc.py": "def test_nothing():\n    pass\n"}


def _mut(repo: Path) -> list[str]:
    return ["--repo", str(repo), "--base", "main", "--include", "pkg", "--timeout", "60", "tests"]


def test_diffmut_finds_survivors_of_a_weak_test_and_restores_the_file(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"pkg/calc.py": CALC, "tests/test_calc.py": "from pkg.calc import less\n\n\n"
                  "def test_runs():\n    less(1, 2)\n"})
    (repo / "pkg/calc.py").chmod(stat.S_IREAD)  # the working tree is never written: mutants go into copies
    assert diffmut.main(_mut(repo)) == 1
    out = capsys.readouterr().out
    assert "survived  pkg/calc.py:2: < -> >=" in out and "FAIL: 0 of" in out
    assert (repo / "pkg/calc.py").read_text(encoding="utf-8") == CALC


def test_diffmut_passes_when_the_tests_pin_the_line_down(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"pkg/calc.py": CALC, "tests/test_calc.py": "from pkg.calc import less\n\n\n"
                  "def test_less():\n    assert less(1, 2) is True\n    assert less(2, 1) is False\n"
                  "    assert less(1, 1) is False\n"})
    assert diffmut.main(_mut(repo)) == 0
    assert "PASS" in capsys.readouterr().out


def test_diffmut_refuses_a_mark_without_a_reason(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"pkg/calc.py": CALC.replace("a < b", "a < b  # mutation: ok")})
    assert diffmut.main(_mut(repo)) == 2
    assert "needs a reason" in capsys.readouterr().out


def test_diffmut_refuses_to_run_on_failing_tests(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"pkg/calc.py": CALC, "tests/test_calc.py": "def test_broken():\n    assert False\n"})
    assert diffmut.main(_mut(repo)) == 2
    assert "fail before any mutation" in capsys.readouterr().err


def test_diffmut_with_nothing_changed_passes(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    assert diffmut.main(_mut(repo)) == 0
    assert "no mutants" in capsys.readouterr().out


def test_diffmut_counts_a_hanging_test_run_as_a_timeout(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"pkg/calc.py": CALC, "tests/test_calc.py": "import time\n\n\ndef test_slow():\n    time.sleep(30)\n"})
    args = _mut(repo)
    args[args.index("--timeout") + 1] = "1"
    assert diffmut.main(args) == 2  # the run before any mutation timed out, so it never passed
    assert "fail before any mutation" in capsys.readouterr().err


def test_diffmut_runs_copies_side_by_side_with_the_same_result(tmp_path, capfd):
    repo = _repo(tmp_path, SETUP)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"pkg/calc.py": CALC, "tests/test_calc.py": "from pkg.calc import less\n\n\n"
                  "def test_less():\n    assert less(1, 2) is not None\n"})  # kills `return None` only
    args = _mut(repo)
    assert diffmut.main([*args[:-1], "--jobs", "1", "tests"]) == 1
    one = [line for line in capfd.readouterr().out.splitlines() if not line.startswith("[")]
    assert diffmut.main([*args[:-1], "--jobs", "3", "tests"]) == 1
    out = capfd.readouterr().out
    assert [line for line in out.splitlines() if not line.startswith("[")] == one
    assert "passed in" not in out  # pytest's own output stays out of the report


def test_diffmut_refuses_when_the_copy_cannot_import_the_code(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    _git(repo, "checkout", "-q", "-b", "work")
    _write(repo, {"pkg/calc.py": CALC, "pkg/__init__.py": "raise ImportError('broken on purpose')\n"})
    assert diffmut.main(_mut(repo)) == 2
    err = capsys.readouterr().err
    assert "pkg is imported from nowhere, not the copy" in err and "broken on purpose" in err


def test_a_git_failure_is_reported_not_raised(tmp_path, capsys):
    repo = _repo(tmp_path, SETUP)
    assert diffmut.main(["--repo", str(repo), "--base", "no-such-branch", "tests"]) == 2
    err = capsys.readouterr().err
    assert "diffmut: git failed" in err and "no-such-branch" in err
    assert diffcov.main(["--repo", str(repo), "--base", "no-such-branch", "--report", str(_coverage(repo, [], []))]) == 2
    err = capsys.readouterr().err
    assert "diffcov: git failed" in err and "no-such-branch" in err


def test_a_test_run_past_its_timeout_is_a_timeout(tmp_path):
    (tmp_path / "test_slow.py").write_text("import time\n\n\ndef test_slow():\n    time.sleep(30)\n")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    assert _runner(tmp_path, ["test_slow.py"], 1, env)() == "timeout"


def test_a_passing_and_a_failing_run(tmp_path):
    (tmp_path / "test_ok.py").write_text("def test_ok():\n    pass\n")
    (tmp_path / "test_bad.py").write_text("def test_bad():\n    assert False\n")
    env = dict(os.environ)
    assert _runner(tmp_path, ["test_ok.py"], 60, env)() == "passed"
    assert _runner(tmp_path, ["test_bad.py"], 60, env)() == "failed"


def test_copy_tree_leaves_out_git_caches_and_build_output(tmp_path):
    repo = _repo(tmp_path, {"src/p/__init__.py": "", "build/x.py": "", "src/p/build/keep.py": "",
                            "src/p/__pycache__/m.pyc": "", "node_modules/n.js": "", ".coverage.abc": "",
                            "coverage.json": "{}", "x.egg-info/PKG-INFO": "", "notes.txt": "uncommitted"})
    copy_tree(repo, tmp_path / "copy")
    kept = sorted(p.relative_to(tmp_path / "copy").as_posix() for p in (tmp_path / "copy").rglob("*") if p.is_file())
    assert kept == ["notes.txt", "src/p/__init__.py", "src/p/build/keep.py"]


def test_a_package_imported_from_outside_the_copy_is_a_problem(tmp_path):
    problems = _import_problems(tmp_path, ["json"], dict(os.environ))
    assert len(problems) == 1 and problems[0].startswith("json is imported from ") and "not the copy" in problems[0]


def test_copy_tree_keeps_symlinks_as_links(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "real.py").write_text("x = 1\n")
    try:
        (repo / "link.py").symlink_to("real.py")
    except OSError:
        pytest.skip("this platform can't make symlinks here")
    copy_tree(repo, tmp_path / "copy")
    assert (tmp_path / "copy" / "link.py").is_symlink()


def test_copy_tree_makes_read_only_files_writable_in_the_copy(tmp_path):
    """Mutants are written into the copy, so a file read-only in the working tree must be writable there."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "locked.py").write_text("x = 1\n")
    (repo / "locked.py").chmod(stat.S_IREAD)
    copy_tree(repo, tmp_path / "copy")
    assert (tmp_path / "copy" / "locked.py").stat().st_mode & stat.S_IWUSR
    assert not (repo / "locked.py").stat().st_mode & stat.S_IWUSR  # the original is left as it was
