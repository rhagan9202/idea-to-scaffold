# ruff: noqa: F811 - pytest fixtures are imported, then named as parameters
"""Phase 14: the open doors the round 5 review found, closed.

Each test started as one of the reviewer's experiments (the IDs are the review's), which passed while the door was
open. Each now asserts the fixed behaviour, so the gate, `its land` and the state they rest on can't quietly reopen.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from pathlib import Path

import pytest

import idea_to_scaffold
from idea_to_scaffold import claims as cl
from idea_to_scaffold import heldout, locking
from idea_to_scaffold.cli import main

from .test_gate import claim  # noqa: F401 - fixtures
from .test_landing import git_identity, py, remote, repo  # noqa: F401 - fixtures
from .test_loop import held_out, stored
from .test_node import HONEST as NODE_HONEST
from .test_node import needs_node, node_repo  # noqa: F401 - fixtures
from .test_parallel import git, run_json, set_field, status_in
from .test_results import BROKEN, HONEST, PYTEST, STORE, TEST, real  # noqa: F401 - fixtures

STACKS = Path(idea_to_scaffold.__file__).parent / "templates" / "stacks"
WEAK_TEST = "from streak.store import add\n\n\ndef test_add_exists():\n    assert callable(add)\n"
HELD = ("from pathlib import Path\n\n\ndef test_store_adds_held_out():\n"
        "    assert 'def add' in Path('src/streak/store.py').read_text()\n")


def commit(root: Path, msg: str = "wip") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", msg)


def kinds(out: dict) -> set[str]:
    return {f["kind"] for f in out.get("error", {}).get("findings", out.get("findings", []))}


def done(wt: Path, capsys, *flags: str) -> tuple[int, dict]:
    return run_json(capsys, "done", "T-2.1", str(wt), *flags)


# --- T1: the remote is asked, not the local copy of it --------------------------------------------------------------

def test_t1_a_main_moved_with_its_remote_tracking_ref_is_still_refused(claim: Path, repo: Path, remote: Path,
                                                                       capsys):
    git(repo, "fetch", "-q", "origin")
    assert run_json(capsys, "land", "--dir", str(repo))[0] == 3  # records main as trusted (nothing to land)
    # the agent, in its worktree: a commit on top of main that waives its own test deletion, then main moved, and
    # the local copy of origin/main with it (which the trust rule used to read)
    wt_main = claim.parent / "agent-main"
    git(claim, "worktree", "add", "-q", "--detach", str(wt_main), "main")
    set_field(wt_main, "T-2.1", "Waiver", "2026-11-28; test-changes; looks fine")
    forged = git(wt_main, "rev-parse", "HEAD")
    git(claim, "update-ref", "refs/heads/main", forged)
    git(claim, "update-ref", "refs/remotes/origin/main", forged)
    git(repo, "reset", "-q", "--hard")
    code, out = run_json(capsys, "status", str(repo))
    assert code == 0 and [w["kind"] for w in out["warnings"]] == ["main_moved"], out
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["error"]["code"] == "base_untrusted", out
    assert [c.split(" ", 1)[1] for c in out["error"]["commits"]] == ["set Waiver on T-2.1"], out


def test_t1_a_remote_that_cant_be_reached_vouches_for_nothing(claim: Path, repo: Path, remote: Path, capsys):
    assert run_json(capsys, "land", "--dir", str(repo))[0] == 3
    (claim / "NOTES.txt").write_text("not through its\n")
    commit(claim, "moved by hand")
    git(claim, "push", "-q", "origin", "HEAD:main")  # on the remote, so it would vouch for the commit
    git(claim, "update-ref", "refs/heads/main", "HEAD")
    git(repo, "reset", "-q", "--hard")
    remote.rename(remote.with_name("gone.git"))  # but the remote can't be reached to ask
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["error"]["code"] == "base_untrusted", out
    assert "couldn't be reached to ask" in out["error"]["message"]
    remote.with_name("gone.git").rename(remote)  # reachable again: the pushed commit is the remote's, so trusted
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 3 and out["base_trust"] == "trusted", out


# --- P1, P2: the pull-request gate's defaults ----------------------------------------------------------------------

def test_p1_a_pull_request_that_names_no_item_fails_the_scaffolded_ci_gate(repo: Path, capsys):
    git(repo, "checkout", "-q", "-b", "copilot/tidy-up")
    (repo / "tests/test_smoke.py").unlink()  # deletes a test
    (repo / "src/streak/store.py").write_text("x = 1\n")
    commit(repo, "tidy up")
    assert "its gate HEAD . --require-item --stage changes\n" in (repo / ".github/workflows/ci.yml").read_text()
    code, out = run_json(capsys, "gate", "HEAD", str(repo), "--require-item")  # what the scaffolded ci.yml runs
    assert code == 12 and not out["passed"] and out["reason"] == "no_item", out
    assert "[T-n.m] in the pull request's title" in out["message"]


@pytest.mark.parametrize("stack", ["python", "node"])
@pytest.mark.parametrize("workflow", ["ci.yml", "its-gate.yml"])
def test_p1_the_scaffolded_ci_runs_with_a_read_only_token_and_pinned_actions(stack: str, workflow: str):
    text = (STACKS / stack / ".github/workflows" / workflow).read_text()
    assert "--require-item" in text
    assert re.search(r"^permissions:\n  contents: read$", text, re.M), text
    steps = re.findall(r"^\s*- uses: (\S+)", text, re.M)
    checkouts = [s for s in steps if s.startswith("actions/checkout@")]
    assert steps and checkouts
    assert all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", s) for s in steps), steps  # pinned to a commit
    assert text.count("persist-credentials: false") == len(checkouts), text  # no token left in .git/config


def test_p2_a_pull_request_for_a_done_item_is_refused(repo: Path, capsys):
    assert status_in(repo, "T-1.1") == "done"
    git(repo, "checkout", "-q", "-b", "codex/T-1.1-more-setup")
    (repo / "src/streak/streak.py").write_text("def streak(): return 99\n")  # T-2.2's file
    commit(repo, "more setup [T-1.1]")
    code, out = run_json(capsys, "gate", "HEAD", str(repo), "--no-verify", "--require-item")
    assert code == 12 and not out["passed"] and out["reason"] == "item_done", out
    assert out["id"] == "T-1.1" and out["checks"] == []


def test_p2_a_pull_request_for_a_dropped_item_or_one_with_no_touches_is_refused(repo: Path, capsys):
    set_field(repo, "T-2.2", "Status", "dropped")
    set_field(repo, "T-2.3", "Touches", "")
    text = (repo / "docs/planning/07-backlog.md").read_text().replace("- **Touches:** \n", "")
    (repo / "docs/planning/07-backlog.md").write_text(text)
    git(repo, "commit", "-qam", "T-2.3 without Touches")
    for ident, reason in (("T-2.2", "item_dropped"), ("T-2.3", "no_touches")):
        git(repo, "checkout", "-q", "-B", f"codex/{ident}-x", "main")
        (repo / "src/streak/store.py").write_text("def add(): ...\n")
        commit(repo, f"work [{ident}]")
        code, out = run_json(capsys, "gate", "HEAD", str(repo), "--no-verify")
        assert code == 12 and out["reason"] == reason and out["id"] == ident, out


def test_the_pull_requests_title_names_the_item(repo: Path, tmp_path: Path, capsys, monkeypatch):
    git(repo, "checkout", "-q", "-b", "copilot/fix-12")
    (repo / "src/streak/store.py").write_text("def add(a, b):\n    return a + b\n")
    commit(repo, "add to the store")  # no [T-n.m] in the branch or the commit
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"title": "Add to the store [T-2.1]"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    code, out = run_json(capsys, "gate", "HEAD", str(repo), "--no-verify", "--require-item")
    assert code == 0 and out["id"] == "T-2.1" and out["found_by"] == "pr_title", out
    code, out = run_json(capsys, "gate", "copilot/fix-12", str(repo), "--no-verify")  # the title is HEAD's only
    assert code == 0 and out["reason"] == "no_item", out


# --- G4, G4b: done only through the gate ---------------------------------------------------------------------------

def test_g4_set_status_cant_mark_an_item_done(repo: Path, capsys):
    code, out = run_json(capsys, "set-status", "T-2.1", "done", str(repo))
    assert code == 1 and out["error"]["code"] == "use_done" and "its done T-2.1" in out["error"]["message"], out
    assert status_in(repo, "T-2.1") != "done"
    assert run_json(capsys, "set-status", "T-2.1", "blocked", str(repo))[0] == 0  # every other status still goes


def test_g4_land_runs_red_on_parent_on_a_branch_that_set_its_own_status(real: Path, repo: Path, capsys):
    (real / STORE).write_text(BROKEN + "# touched\n")
    (real / "tests/test_more.py").write_text(WEAK_TEST)  # passes on the parent: shows nothing
    set_field(repo, "T-2.1", "Verify", f"`{PYTEST.replace(TEST, 'tests/test_more.py')}`")
    git(real, "merge", "-q", "--no-edit", "main")
    code, out = done(real, capsys, "--check")
    assert code == 12 and kinds(out) == {"tests_pass_on_parent"}  # its done refuses it
    assert main(["set-status", "T-2.1", "done", str(real)]) == 1  # the escape hatch no longer takes done
    set_field(real, "T-2.1", "Status", "done")  # so the agent writes it by hand
    commit(real, "done [T-2.1]")
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["landed"] == [], out
    skipped = out["skipped"][0]
    assert skipped["reason"] == "test_changes" and kinds(skipped) == {"tests_pass_on_parent"}, skipped
    assert skipped["red_on_parent"]["ran"] and skipped["red_on_parent"]["passed_on_parent"], skipped


def test_g4b_an_item_marked_done_by_hand_fails_drift_check(repo: Path, capsys):
    (repo / STORE).write_text(BROKEN + "# touched\n")
    set_field(repo, "T-2.1", "Status", "done")  # the plain flow, no gate: what set-status done used to do
    commit(repo, "store [T-2.1]")
    code, out = run_json(capsys, "drift", str(repo), "--check")
    assert code == 8 and out["drifted"] == [] and out["unverified"] == ["T-2.1"], out
    assert {"id": "T-2.1", "reason": "never_verified"}.items() <= next(
        u for u in out["unknown"] if u["id"] == "T-2.1").items()
    assert run_json(capsys, "drift", str(repo))[0] == 0  # without --check it only reports
    capsys.readouterr()
    assert main(["drift", str(repo)]) == 0
    assert "never verified" in capsys.readouterr().out


def test_g4b_an_item_done_with_no_verify_fails_drift_check(real: Path, repo: Path, capsys):
    (real / STORE).write_text(HONEST)
    assert done(real, capsys, "--no-verify")[0] == 0
    commit(real, "store [T-2.1]")
    assert run_json(capsys, "land", "--dir", str(repo), "--no-verify")[0] == 0
    code, out = run_json(capsys, "drift", str(repo), "--check")
    assert code == 8 and out["unverified"] == ["T-2.1"], out
    code, out = run_json(capsys, "verify", "--drifted", str(repo), "--commit")  # which checks them
    assert code == 0 and [v["id"] for v in out["verified"]] == ["T-2.1"] and not out["failed"], out
    assert run_json(capsys, "drift", str(repo), "--check")[0] == 0


# --- held-out tests: hidden from the agent's CI log, and from its brief when there are none -------------------------

def test_a_held_out_failure_in_its_gate_shows_only_counts(repo: Path, capsys):
    held_out(repo, {"T-2.1/test_store_held_out.py": HELD})
    git(repo, "checkout", "-q", "-b", "claude/T-2.1-store")
    (repo / "src/streak/store.py").write_text("def remove():\n    return 1\n")
    commit(repo, "a store that can't add")
    code, out = run_json(capsys, "gate", "HEAD", str(repo))
    assert code == 5 and out["held_out_failed"] == ["T-2.1"], out
    check = next(c for c in out["checks"] if c["name"] == "acceptance")
    assert check["held_out_hidden"] and "1 of 1 held-out test(s) of T-2.1 failed" in check["output"], check
    assert set(check.get("results") or {}) <= set(heldout.COUNTS)
    assert "test_store_adds_held_out" not in json.dumps(out) and "'def add'" not in json.dumps(out)
    capsys.readouterr()
    assert main(["gate", "HEAD", str(repo)]) == 5
    text = capsys.readouterr().out
    assert "test_store_adds_held_out" not in text and "held-out test(s) of T-2.1 failed" in text, text
    code, out = run_json(capsys, "gate", "HEAD", str(repo), "--show-held-out")  # the lead's own look
    check = next(c for c in out["checks"] if c["name"] == "acceptance")
    assert code == 5 and "held_out_hidden" not in check and "test_store_adds_held_out" in check["output"], check


def test_the_brief_says_nothing_of_held_out_tests_an_item_doesnt_have(repo: Path, capsys):
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": HELD})
    code, out = run_json(capsys, "brief", "T-2.2", str(repo))
    assert code == 0 and not out["held_out"] and "Held-out" not in out["brief"], out["brief"]
    code, out = run_json(capsys, "brief", "T-2.1", str(repo))
    assert code == 0 and out["held_out"] and "Held-out acceptance tests, not in your checkout" in out["brief"]
    assert "tests/acceptance" not in out["brief"]  # where they are stays unsaid


@needs_node
def test_npm_test_leaves_out_the_held_out_tests(node_repo: Path):
    (node_repo / "src/store.js").write_text(NODE_HONEST)
    folder = node_repo / "tests/acceptance/T-2.1"
    folder.mkdir(parents=True)
    (folder / "store.test.js").write_text('import { test } from "node:test";\nimport assert from "node:assert";\n\n'
                                          'test("held out expected value", () => assert.equal(1, 2));\n')
    nested = node_repo / "tests/unit"
    nested.mkdir()
    (nested / "more.test.js").write_text('import { test } from "node:test";\n\ntest("nested test runs", () => {});\n')
    npm = "npm.cmd" if os.name == "nt" else "npm"
    proc = subprocess.run([npm, "test"], cwd=node_repo, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "nested test runs" in proc.stdout and "held out expected value" not in proc.stdout, proc.stdout


# --- C5: state written under the lock ------------------------------------------------------------------------------

def test_c5_two_review_records_at_once_both_keep(repo: Path, monkeypatch):
    both_read = threading.Barrier(2)
    load = cl._load_json

    def slow(path: Path) -> dict:
        data = load(path)
        if path.name == "reviews.json":
            try:  # both would read before either writes, but the lock lets only one read at a time
                both_read.wait(timeout=0.5)
            except threading.BrokenBarrierError:
                pass
        return data

    monkeypatch.setattr(cl, "_load_json", slow)
    errors: list[BaseException] = []

    def record(ident: str) -> None:
        try:
            cl.record_review(repo, ident, prompt={"digest": ident, "at": "now"})
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=record, args=(i,)) for i in ("T-2.1", "T-2.2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    kept = load(locking.state_dir(repo) / "reviews.json")
    assert sorted(kept) == ["T-2.1", "T-2.2"], kept
    assert not list(locking.state_dir(repo).glob(".*.tmp"))  # no temp file left behind


# --- T3: git config an agent's worktree can write is looked at before land runs git on it --------------------------

@pytest.mark.skipif(os.name == "nt", reason="the planted filter is a sh one-liner")
def test_t3_a_smudge_filter_planted_from_the_worktree_is_refused_before_it_runs(real: Path, repo: Path, capsys):
    common = Path(git(real, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    marker = real.parent / "filter-ran"
    git(real, "config", "filter.its-x.smudge", f"sh -c 'echo \"$PWD\" >> {marker}; cat'")
    (common / "info").mkdir(exist_ok=True)
    (common / "info/attributes").write_text("*.py filter=its-x\n")
    (real / STORE).write_text(HONEST)
    assert done(real, capsys)[0] == 0
    marker.unlink(missing_ok=True)
    commit(real, "implement add [T-2.1]")
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["error"]["code"] == "repo_config_changed", out
    assert {"local:filter.its-x.smudge", "info/attributes"} <= set(out["error"]["keys"]), out
    assert not marker.exists()  # refused before land checked anything out
    code, out = run_json(capsys, "status", str(repo))
    assert "repo_config_changed" not in [w["kind"] for w in out["warnings"]]  # nothing recorded yet to differ from
    code, out = run_json(capsys, "land", "--dir", str(repo), "--accept-base")  # the lead looked: they're theirs
    assert code == 0 and [x["id"] for x in out["landed"]] == ["T-2.1"], out


def test_t3_a_remote_url_changed_after_land_recorded_it_is_refused(claim: Path, repo: Path, remote: Path,
                                                                   tmp_path: Path, capsys):
    assert run_json(capsys, "land", "--dir", str(repo))[0] == 3  # records the config as it is
    git(claim, "config", "remote.origin.url", str(tmp_path / "elsewhere.git"))  # from the agent's worktree
    code, out = run_json(capsys, "land", "--dir", str(repo))
    assert code == 7 and out["error"]["code"] == "repo_config_changed", out
    assert out["error"]["keys"] == ["local:remote.origin.url"], out
    code, out = run_json(capsys, "status", str(repo))
    assert "repo_config_changed" in [w["kind"] for w in out["warnings"]], out
    git(claim, "config", "remote.origin.url", str(remote))  # put back: nothing differs
    assert run_json(capsys, "land", "--dir", str(repo))[0] == 3
