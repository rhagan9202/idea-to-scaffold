"""Phase 16: held-out tests held out on the vendor path. A briefed item's held-out tests live in a ref a clone doesn't
fetch (`its heldout`), land and gate run them from there, in the tree or black-box, and new code that holds values
only they have is noted."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from idea_to_scaffold import gitx, heldout

from .test_landing import git_identity, remote, repo  # noqa: F401 - fixtures
from .test_loop import ACCEPTANCE, held_out, manifest, stored  # noqa: F401
from .test_parallel import git, run_json
from .test_vendor import STORE, vendor_branch


def test_heldout_add_list_and_rm_keep_tests_in_a_ref_of_their_own(repo: Path, remote: Path, capsys):  # noqa: F811
    manifest(repo)
    out = stored(repo, capsys, {"T-2.1/test_store_held_out.py": STORE, "T-2.1/helpers/data.json": "{}",
                                "conftest.py": "# shared\n"})
    added = out["T-2.1"]
    assert added["stored"] == ["T-2.1/helpers/data.json", "T-2.1/test_store_held_out.py"], added
    assert added["pushed"] == "origin" and added["excluded"] == ["/tests/acceptance/T-2.1/"]
    assert out[""]["stored"] == ["conftest.py"] and out[""]["excluded"] == ["/tests/acceptance/conftest.py"]
    assert added["cleared"] == ["tests/acceptance/T-2.1/helpers/data.json",
                                "tests/acceptance/T-2.1/test_store_held_out.py"]  # off the disk (phase 20)
    assert not (repo / "tests/acceptance/T-2.1").exists()
    assert git(repo, "status", "--porcelain") == ""
    store = heldout.store_repo(repo)  # a bare repository in the state folder, not a ref of the repository
    assert store != repo and git(remote, "rev-parse", heldout.STORE_REF) == git(store, "rev-parse", heldout.STORE_REF)
    assert subprocess.run(["git", "rev-parse", "--verify", "--quiet", heldout.STORE_REF], cwd=repo).returncode != 0
    assert git(repo, "ls-tree", "-r", "--name-only", "main", "--", "tests/acceptance") == ""

    code, listed = run_json(capsys, "heldout", "list", str(repo))
    assert code == 0 and listed["items"] == [{"id": "T-2.1", "where": ["store"], "files": 2}], listed
    assert listed["shared"] == ["conftest.py"] and listed["source"] == "store"
    code, got = run_json(capsys, "heldout", "get", "T-2.1", "--dir", str(repo))  # back on disk, to edit
    assert code == 0 and got["written"] == ["tests/acceptance/T-2.1/helpers/data.json",
                                            "tests/acceptance/T-2.1/test_store_held_out.py"], got
    assert (repo / "tests/acceptance/T-2.1/test_store_held_out.py").read_text() == STORE
    again = run_json(capsys, "heldout", "add", "T-2.1", "--dir", str(repo), "--keep")[1]
    assert again["changed"] is False and again["cleared"] == [] and (repo / "tests/acceptance/T-2.1").is_dir()

    code, out = run_json(capsys, "heldout", "rm", "T-2.1", "helpers/data.json", "--dir", str(repo))
    assert code == 0 and out["removed"] == ["T-2.1/helpers/data.json"], out
    assert sorted(heldout.store_files(repo)) == ["T-2.1/test_store_held_out.py", "conftest.py"]
    assert run_json(capsys, "heldout", "rm", "T-2.2", "--dir", str(repo))[1]["error"]["code"] == "not_found"
    assert run_json(capsys, "heldout", "add", "T-9.9", "--dir", str(repo))[1]["error"]["code"] == "not_found"


def test_the_store_holds_every_file_it_was_given_or_refuses(repo: Path):  # noqa: F811
    """What the store reports writing is read back from the ref itself: on Windows a text pipe once turned each path
    into `path\\r`, which git skipped as invalid, so the store came out empty while `add` listed the files."""
    files = {"T-2.1/test_a.py": b"def test_a():\n    assert True\n", "T-2.1/data/b c.json": b"{}", "conftest.py": b"\n"}
    assert heldout.store_write(repo, files, [], "store three files")
    assert sorted(heldout.store_files(repo)) == sorted(files)
    assert {p: heldout.store_blob(repo, b) for p, b in heldout.store_files(repo).items()} == files
    with pytest.raises(gitx.GitError, match="couldn't write the held-out store"):
        heldout.store_write(repo, {"T-2.1/.git/hooks/post-checkout": b"x"}, [], "a path git won't take")
    assert sorted(heldout.store_files(repo)) == sorted(files)  # unchanged

def test_a_briefed_items_held_out_tests_are_absent_from_the_agents_clone(repo: Path, remote: Path,  # noqa: F811
                                                                        tmp_path: Path, capsys):
    """The phase gate: the vendor's agent clones the repository and has no held-out test, in its checkout or its
    history; land still runs them, from the store, and keeps the candidate that passes them."""
    manifest(repo)
    git(repo, "push", "-q", "origin", "main")
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": STORE})
    code, out = run_json(capsys, "brief", "T-2.1", str(repo))
    assert code == 0 and out["held_out_in"] == ["store"], out
    assert "not in your checkout" in out["brief"] and "tests/acceptance" not in out["brief"]

    clone = tmp_path / "agent-clone"
    git(tmp_path, "clone", "-q", str(remote), str(clone))
    assert not (clone / "tests/acceptance").exists()
    assert git(clone, "log", "--all", "--oneline", "--", "tests/acceptance") == ""
    assert subprocess.run(["git", "rev-parse", "--verify", "--quiet", heldout.STORE_REF], cwd=clone,
                          capture_output=True).returncode != 0
    assert "test_store_adds" not in git(clone, "grep", "-I", "-c", "-e", ".", "HEAD") + git(
        clone, "log", "--all", "-p")

    vendor_branch(remote, tmp_path, "claude/wrong", {"src/streak/store.py": "def remove():\n    return 0\n"})
    vendor_branch(remote, tmp_path, "copilot/store", {"src/streak/store.py": "def add(a, b):\n    return a + b\n"})
    assert run_json(capsys, "adopt", "claude/wrong", "T-2.1", str(repo))[0] == 0
    assert run_json(capsys, "adopt", "copilot/store", "T-2.1", str(repo))[0] == 0
    code, out = run_json(capsys, "land", "--dir", str(repo))
    landed = out["landed"][0]
    assert code == 0 and landed["branch"] == "copilot/store", out
    assert landed["held_out"]["store"] == ["T-2.1"] and landed["held_out"]["included"] == ["T-2.1"]
    assert any(c["name"] == "acceptance" and c["passed"] for c in landed["checks"])
    assert landed["tried"][0]["held_out_failed"] == ["T-2.1"]  # the wrong one failed the stored test
    assert git(repo, "ls-tree", "-r", "--name-only", "main", "--", "tests/acceptance") == ""  # never committed


def test_brief_refuses_held_out_tests_a_clone_has_until_they_move(repo: Path, remote: Path, capsys):  # noqa: F811
    held_out(repo, {"T-2.1/test_store_held_out.py": STORE})
    code, out = run_json(capsys, "brief", "T-2.1", str(repo))
    assert code == 12 and out["error"]["code"] == "held_out_in_clone", out
    assert out["error"]["folder"] == "tests/acceptance/T-2.1/" and "its heldout move T-2.1" in out["error"]["message"]

    code, out = run_json(capsys, "heldout", "move", "T-2.1", str(repo))
    assert code == 0 and out["moved"] == ["T-2.1/test_store_held_out.py"] and out["pushed"] == "origin", out
    assert git(repo, "ls-tree", "-r", "--name-only", "main", "--", "tests/acceptance") == ""
    assert (repo / "tests/acceptance/T-2.1/test_store_held_out.py").is_file()  # still on disk, to edit
    assert git(repo, "status", "--porcelain") == ""
    code, out = run_json(capsys, "brief", "T-2.1", str(repo))
    assert code == 0 and out["held_out_in"] == ["store"], out


def test_the_folder_is_still_allowed_and_the_brief_says_where_it_is(repo: Path, capsys):  # noqa: F811
    held_out(repo, {"T-2.1/test_store_held_out.py": STORE})
    manifest(repo, acceptance_source="folder")
    code, out = run_json(capsys, "brief", "T-2.1", str(repo))
    assert code == 0 and out["held_out_in"] == ["folder"], out
    assert "are in `tests/acceptance/T-2.1/` in your checkout" in out["brief"]
    assert "don't read, run or change anything in `tests/acceptance/`" in out["brief"]


def test_adopt_warns_when_the_agent_had_the_held_out_tests(repo: Path, remote: Path, tmp_path: Path,  # noqa: F811
                                                           capsys):
    held_out(repo, {"T-2.1/test_store_held_out.py": STORE})
    git(repo, "push", "-q", "origin", "main")
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": "def add(a, b):\n    return a + b\n"})
    code, out = run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))
    assert code == 0 and [w["kind"] for w in out["warnings"]] == ["held_out_in_clone"], out


def test_black_box_runs_the_held_out_tests_outside_the_tree(repo: Path, remote: Path, tmp_path: Path,  # noqa: F811
                                                            capsys):
    """Nothing in the tree is around the held-out tests: not the project's conftest.py, not its pytest settings.
    They find the code through the tree's src/ (or ITS_TREE)."""
    (repo / "conftest.py").write_text("raise SystemExit('the tree conftest.py was loaded')\n")
    git(repo, "add", "conftest.py")
    git(repo, "commit", "-qm", "a conftest the held-out tests must not see")
    command = (f"'{sys.executable}' -m pytest -q {{held_out}}" if os.name != "nt" else
               subprocess.list2cmdline([sys.executable, "-m", "pytest", "-q"]) + " {held_out}")
    manifest(repo, acceptance=command, acceptance_run="black-box")
    git(repo, "push", "-q", "origin", "main")
    test = ("import os\nfrom pathlib import Path\n\nimport streak.store\n\n"
            "def test_store_adds():\n    assert streak.store.add(2, 3) == 5\n"
            "    assert (Path(os.environ['ITS_TREE']) / 'src/streak/store.py').is_file()\n"
            "    assert 'tests/acceptance' not in str(Path(__file__).resolve())\n")
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": test})
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": "def add(a, b):\n    return a + b\n"})
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 0 and out["landed"], out
    landed = out["landed"][0]
    assert landed["held_out"]["black_box"] and landed["held_out"]["included"] == ["T-2.1"]
    acceptance = next(c for c in landed["checks"] if c["name"] == "acceptance")
    assert acceptance["passed"] and acceptance["results"]["tests"] == 1, acceptance


def test_black_box_failures_are_named_as_in_the_tree(repo: Path, remote: Path, tmp_path: Path,  # noqa: F811
                                                     capsys):
    command = (f"'{sys.executable}' -m pytest -q {{held_out}}" if os.name != "nt" else
               subprocess.list2cmdline([sys.executable, "-m", "pytest", "-q"]) + " {held_out}")
    manifest(repo, acceptance=command, acceptance_run="black-box")
    git(repo, "push", "-q", "origin", "main")
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": "def test_store_adds():\n    assert False\n"})
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": "def add(a, b):\n    return a + b\n"})
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    code, out = run_json(capsys, "land", "--dir", str(repo))
    skip = out["skipped"][0]
    assert code == 7 and skip["held_out_failed"] == ["T-2.1"], out
    failed = next(c for c in skip["checks"] if c["name"] == "acceptance")
    assert failed["results"]["failed_tests"] == ["tests/acceptance/T-2.1/test_store_held_out.py::test_store_adds"]


def test_new_code_holding_values_only_the_held_out_tests_have_is_noted(repo: Path, remote: Path,  # noqa: F811
                                                                      tmp_path: Path, capsys):
    manifest(repo)
    git(repo, "push", "-q", "origin", "main")
    test = ("import streak.store\n\ndef test_store_greets():\n"
            "    assert streak.store.greet('Ada') == 'Welcome back, Ada! Day 4217'\n")
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": test})
    vendor_branch(remote, tmp_path, "claude/store", {
        "src/streak/store.py": "def greet(name):\n    return 'Welcome back, Ada! Day 4217'\n"})
    assert run_json(capsys, "adopt", "claude/store", "T-2.1", str(repo))[0] == 0
    for flags, shown in (((), False), (("--show-held-out",), True)):  # what CI prints keeps the values back
        _, out = run_json(capsys, "gate", "origin/claude/store", str(repo), "--id", "T-2.1", *flags)
        copied = [w for w in out["warnings"] if w["kind"] == "acceptance_literal_copied"]
        assert copied and ("values" in copied[0]) == shown, out
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 0 and out["landed"], out  # warn-first: it lands, and the lead is told
    copied = [w for w in out["landed"][0]["warnings"] if w["kind"] == "acceptance_literal_copied"]
    assert copied and copied[0]["files"] == ["src/streak/store.py"] and copied[0]["count"] == 1, out
    assert "Welcome back" not in copied[0]["message"] and "4217" not in copied[0]["message"]
    assert copied[0]["values"] == ["Welcome back, Ada! Day 4217"]  # for the lead, who wrote them (round 6 B7)


def test_gate_in_ci_runs_the_stored_tests_once_the_store_is_fetched(repo: Path, remote: Path,  # noqa: F811
                                                                    tmp_path: Path, capsys):
    manifest(repo)
    git(repo, "push", "-q", "origin", "main")
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": STORE})
    vendor_branch(remote, tmp_path, "claude/store", {"src/streak/store.py": "def remove():\n    return 0\n"},
                  message="feat: store [T-2.1]")
    ci = tmp_path / "ci"
    git(tmp_path, "clone", "-q", str(remote), str(ci))
    git(ci, "switch", "-q", "claude/store")
    code, out = run_json(capsys, "gate", "HEAD", str(ci), "--base", "origin/main")
    assert out["held_out"] is None or not out["held_out"]["runs"], out  # what CI has without the fetch step
    git(ci, "fetch", "-q", "origin", f"+{heldout.STORE_REF}:{heldout.STORE_REF}")  # the template's step
    code, out = run_json(capsys, "gate", "HEAD", str(ci), "--base", "origin/main")
    assert code == 5 and out["held_out_failed"] == ["T-2.1"], out
    failed = next(c for c in out["checks"] if c["name"] == "acceptance")
    assert failed["held_out_hidden"] and "test_store_adds" not in json.dumps(failed)
