"""Phase 18: scale and flow. `its status` reads every claim in a few git processes, `--watch` keeps it current,
stats measure flow and credit the candidate that landed, `ok` has one meaning, and the round 4 leftovers."""
from __future__ import annotations

import io
import itertools
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from idea_to_scaffold import cache as cache_mod
from idea_to_scaffold import claims as cl
from idea_to_scaffold import gate, ledger, service, tips
from idea_to_scaffold import watch as watch_mod
from idea_to_scaffold.cli import commands, main
from idea_to_scaffold.contract import ERRORS
from idea_to_scaffold.package import Package
from idea_to_scaffold.touches import same

from .conftest import EXAMPLE
from .test_gate import TEST, claim, finish  # noqa: F401 - fixtures
from .test_landing import git_identity, py, repo, work_on  # noqa: F401 - fixtures
from .test_parallel import git, run_json, set_field

BACKLOG = "docs/planning/07-backlog.md"


# --- the phase gate: status at 40 claims --------------------------------------------------------------------------

def fast_import(root: Path, commits: list[tuple[str, str, str, dict[str, str]]]) -> None:
    """One commit on each branch, (branch, parent, message, {path: text}), in a single git process."""
    stream = b""
    stamp = int(time.time())
    for branch, parent, message, files in commits:
        msg = message.encode()
        stream += (f"commit refs/heads/{branch}\ncommitter t <t@e> {stamp} +0000\n".encode()
                   + f"data {len(msg)}\n".encode() + msg + f"\nfrom {parent}\n".encode())
        for path, text in files.items():
            data = text.encode()
            stream += f"M 100644 inline {path}\ndata {len(data)}\n".encode() + data + b"\n"
    subprocess.run(["git", "fast-import", "--quiet"], cwd=root, input=stream, check=True, capture_output=True)


def many_claims(root: Path, n: int, *, done: int = 0, shared: tuple[int, ...] = ()) -> None:
    """`n` items claimed on branches, each with a commit of its own: the first `done` marked done on their branch,
    and the items in `shared` all adding `src/streak/shared.py`, differently (so each pair of them conflicts)."""
    def touches(i: int) -> str:
        return "`src/streak/shared.py`" if i in shared else f"`src/streak/f{i}.py`"
    items = "".join(f"\n### T-3.{i} — Item {i}\n- **Milestone:** M2\n- **Status:** todo\n- **Satisfies:** FR-001\n"
                    f"- **Depends on:** —\n- **Touches:** {touches(i)}\n" for i in range(1, n + 1))
    path = root / BACKLOG
    text = path.read_text(encoding="utf-8").rstrip("\n") + "\n" + items
    path.write_text(text, encoding="utf-8", newline="\n")
    git(root, "commit", "-qam", f"{n} items")
    main_sha = git(root, "rev-parse", "main")
    commits = []
    for i in range(1, n + 1):
        branch = cl.create_claim(root, f"T-3.{i}", f"Item {i}", base_ref="main", worktree=None, agent="bench",
                                 switch=False).branch
        files = {"src/streak/shared.py" if i in shared else f"src/streak/f{i}.py": f"value = {i}\n"}
        if i <= done:
            files[BACKLOG] = text.replace(f"### T-3.{i} — Item {i}\n- **Milestone:** M2\n- **Status:** todo",
                                          f"### T-3.{i} — Item {i}\n- **Milestone:** M2\n- **Status:** done")
        commits.append((branch, main_sha, f"work on T-3.{i}", files))
    fast_import(root, commits)


class GitCount:
    """Counts the git processes `its` starts."""

    def __init__(self, monkeypatch):
        self.count = 0
        counter = self
        real = subprocess.Popen

        class Counting(real):  # type: ignore[misc, valid-type]
            def __init__(self, cmd, *args, **kwargs):
                if isinstance(cmd, (list, tuple)) and cmd and Path(str(cmd[0])).stem == "git":
                    counter.count += 1
                super().__init__(cmd, *args, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", Counting)


def timed_status(capsys, root: Path, count: GitCount) -> tuple[float, int, int, dict]:
    count.count = 0
    capsys.readouterr()
    started = time.perf_counter()
    code = main(["status", str(root), "--json"])
    seconds = time.perf_counter() - started
    return seconds, count.count, code, json.loads(capsys.readouterr().out)


def _measured() -> bool:
    """Whether coverage is tracing this run: the changed-lines CI job runs the suite under coverage, which slows the
    code being timed, so the time limit is checked only in the plain test jobs (the process count still is)."""
    try:
        import coverage
    except ImportError:
        return False
    return coverage.Coverage.current() is not None


TIMED_READINGS = 6  # how many times the status is timed before a slow reading counts as a slow command


def test_status_at_40_claims_takes_a_few_git_processes(repo: Path, capsys, monkeypatch):  # noqa: F811
    """The phase 18 gate: `its status` with 40 claims runs in under 0.5 s with under 100 git processes (it took 3.2 s
    and about 1,000 before). Every tip is read with one for-each-ref, one log and one cat-file, and merge-tree runs
    in one process, on a pair of claims only where their own commits change a file in common. The time is checked
    on Linux only: starting a process costs several times more on Windows and macOS, which the count still bounds."""
    many_claims(repo, 40, done=10, shared=(11, 12))
    count = GitCount(monkeypatch)
    cold = timed_status(capsys, repo, count)
    warm = timed_status(capsys, repo, count)  # what each reading of `its status --watch` costs, with the caches
    for _, processes, code, out in (cold, warm):
        assert code == 0 and len(out["claims"]) == 40, out
        assert processes < 100, processes
    states = {c["id"]: c["state"] for c in cold[3]["claims"]}
    assert {i for i in states if states[i] == "ready_to_land"} == {f"T-3.{i}" for i in range(1, 11)}
    clash = {c["id"]: c["conflicts_with"] for c in cold[3]["claims"] if c["conflicts_with"]}
    assert clash == {"T-3.11": [{"id": "T-3.12", "files": ["src/streak/shared.py"]}],
                     "T-3.12": [{"id": "T-3.11", "files": ["src/streak/shared.py"]}]}
    assert cold[3] == warm[3]  # the caches change the cost, never the answer
    if sys.platform.startswith("linux") and not _measured():
        # The fastest of a few readings: the limit is on what the command costs, and a shared CI runner that is
        # busy for a moment makes one reading slow without the command being any slower.
        times = [cold[0], warm[0]]
        while min(times) >= 0.5 and len(times) < TIMED_READINGS:
            times.append(timed_status(capsys, repo, count)[0])
        assert min(times) < 0.5, times


def test_claims_merge_only_where_they_overlap_and_without_merge_tree_stdin(repo: Path, capsys,  # noqa: F811
                                                                            monkeypatch):
    many_claims(repo, 4, shared=(1, 2))
    batches: list[list[tuple[str, str]]] = []
    real = tips._merge_batch
    monkeypatch.setattr(tips, "_merge_batch", lambda root, pairs: batches.append(pairs) or real(root, pairs))
    code, first = run_json(capsys, "claims", str(repo))
    assert code == 0 and len(batches) == 1
    base = git(repo, "rev-parse", "main")
    sha = {c["id"]: git(repo, "rev-parse", c["branch"]) for c in first["claims"]}
    against_base = {(base, sha[f"T-3.{i}"]) for i in range(1, 5)}
    assert set(batches[0]) == against_base | {(sha["T-3.1"], sha["T-3.2"])}  # T-3.3 and T-3.4 share nothing
    run_json(capsys, "claims", str(repo))
    assert len(batches) == 1  # merged once: the merge cache holds each pair by its commits

    # git before 2.40 has no `merge-tree --stdin`: one merge-tree a pair gives the same answer
    store = cache_mod.Cache(repo, "merge").path
    store.unlink()
    original = tips.gitx.run

    def old_git(cwd, *args, **kwargs):
        if args[:1] == ("merge-tree",) and "--stdin" in args:
            return subprocess.CompletedProcess(["git", *args], 129, "", "error: unknown option `stdin'")
        return original(cwd, *args, **kwargs)
    monkeypatch.setattr(tips.gitx, "run", old_git)
    code, again = run_json(capsys, "claims", str(repo))
    assert code == 0 and again == first
    assert [c["conflicts_with"] for c in again["claims"][:2]] == [[{"id": "T-3.2", "files": ["src/streak/shared.py"]}],
                                                                   [{"id": "T-3.1", "files": ["src/streak/shared.py"]}]]


def test_a_cache_keeps_its_newest_entries_and_drops_them_when_its_code_changes(repo: Path,  # noqa: F811
                                                                                monkeypatch):
    kept = cache_mod.Cache(repo, "probe", size=2, code=True)
    for key in ("a", "b", "c"):
        kept.put(key, [key])
    kept.save()
    again = cache_mod.Cache(repo, "probe", size=2, code=True)
    assert (again.get("a"), again.get("b"), again.get("c")) == (None, ["b"], ["c"])
    monkeypatch.setattr(cache_mod, "_stamp", "another version")
    assert cache_mod.Cache(repo, "probe", code=True).get("c") is None  # an upgrade works everything out again
    again.path.write_text("{not json", encoding="utf-8")
    assert cache_mod.Cache(repo, "probe", code=True).data == {}  # a broken cache is only a slower run


# --- its status --watch ----------------------------------------------------------------------------------------

def test_watch_reads_again_when_something_changes_or_a_minute_passes(mini: Path):
    pkg = Package.load(mini)
    now = [0.0]
    reads: list[float] = []
    sleeps = itertools.count(1)

    def sleep(seconds: float) -> None:
        now[0] += seconds
        if next(sleeps) == 3:  # the backlog changes between the third and the fourth look
            path = mini / "planning/07-backlog.md"
            path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    def read(fetch_now: bool) -> dict:
        reads.append(now[0])
        return {"schema": 1, "ok": True, "claims": []}

    shown: list[dict] = []
    assert watch_mod.watch(pkg, read, shown.append, interval=2.0, sleep=sleep, clock=lambda: now[0],
                           readings=3) == 0
    assert reads == [0.0, 6.0, 66.0] and len(shown) == 3  # at once, on the change, then a minute after


def test_watch_notifies_when_a_claim_enters_needs_you_or_ready_to_land(mini: Path, tmp_path: Path, monkeypatch):
    pkg = Package.load(mini)
    log = tmp_path / "notified.txt"
    readings = iter([
        [{"id": "T-1.1", "attention": "needs_you", "state": "blocked", "blocked_reason": "which store?"}],
        [{"id": "T-1.1", "attention": "needs_you", "state": "blocked", "blocked_reason": "which store?"},
         {"id": "T-1.2", "attention": "ready_to_land", "state": "ready_to_land"}],
        [{"id": "T-1.1", "attention": "working", "state": "working"},
         {"id": "T-1.2", "attention": "ready_to_land", "state": "ready_to_land"}],
        [{"id": "T-1.1", "attention": "needs_you", "state": "conflicts"},
         {"id": "T-1.2", "attention": "ready_to_land", "state": "ready_to_land"}],
    ])
    clock = itertools.count(0, 61)  # a minute and more between looks: every look reads
    command = py("import os; open(os.environ['LOG'], 'a', encoding='utf-8').write("
                 "os.environ['ITS_ID'] + ' ' + os.environ['ITS_ATTENTION'] + ' ' + os.environ['ITS_MESSAGE'] + '\\n')")
    monkeypatch.setenv("LOG", str(log))
    watch_mod.watch(pkg, lambda fetch_now: {"ok": True, "claims": next(readings)}, lambda payload: None,
                    notify_command=command, sleep=lambda s: None, clock=lambda: float(next(clock)), readings=4)
    assert log.read_text(encoding="utf-8").splitlines() == [  # not T-1.1 at first: it was on screen from the start
        "T-1.2 ready_to_land T-1.2 ready to land",
        "T-1.1 needs_you T-1.1 needs you: conflicts",
    ]
    assert watch_mod.message({"id": "T-1.1", "attention": "needs_you", "state": "blocked",
                              "blocked_reason": "which store?"}) == "T-1.1 needs you: blocked (which store?)"


def test_status_watch_prints_a_json_line_per_reading(repo: Path, capsys, monkeypatch):  # noqa: F811
    clock = itertools.count(0, 61)
    monkeypatch.setattr(service, "watch_status", lambda *a, **k: watch_mod.watch(
        *a, **k, sleep=lambda s: None, clock=lambda: float(next(clock)), readings=2))
    capsys.readouterr()
    assert main(["status", str(repo), "--watch", "--json"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and all(json.loads(x)["ok"] for x in lines)
    capsys.readouterr()
    assert main(["status", str(repo), "--notify", "true", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
    assert main(["status", str(repo), "--watch", "--interval", "0"]) == 2


# --- stats that measure flow ------------------------------------------------------------------------------------

def records(pkg: Package, item: str, *entries: tuple[float, str, str, dict]) -> None:
    """Write an item's ledger as it would be, at hours after a fixed start."""
    folder = ledger.runs_dir(pkg)
    folder.mkdir(parents=True, exist_ok=True)
    start = 1_790_000_000
    with (folder / f"{item}.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
        for hours, event, outcome, fields in entries:
            ts = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(start + hours * 3600))
            fh.write(json.dumps({"ts": ts, "item": item, "event": event, "outcome": outcome, **fields}) + "\n")


def test_stats_measure_flow_and_credit_the_candidate_that_landed(repo: Path, capsys):  # noqa: F811
    pkg = Package.load(repo)
    records(pkg, "T-2.1", (0, "start", "started", {"agent": "claude", "touches": 2}),
            (2, "done", "passed", {"agent": "claude"}), (3, "review", "passed", {}),
            (5, "land", "landed", {"branch": "its/T-2.1-store", "adopted": False}))
    records(pkg, "T-2.2", (0, "adopt", "claimed", {"branch": "claude/streak", "agent": "claude", "touches": 1}),
            (1, "adopt", "candidate_added", {"branch": "codex/streak", "agent": "codex", "touches": 1}),
            (4, "land", "check_failed", {"branch": "claude/streak", "agent": "claude", "adopted": True}),
            (4.5, "land", "landed", {"branch": "codex/streak", "agent": "codex", "adopted": True}))
    records(pkg, "T-1.1", (0, "start", "started", {"agent": "claude", "touches": 1}),
            (1, "done", "passed", {"agent": "claude"}), (2, "land", "landed", {"adopted": False}),
            (9, "start", "started", {"agent": "claude"}))
    git(repo, "commit", "-q", "--allow-empty", "-m", 'Revert "Land T-2.1: Store"')
    git(repo, "commit", "-q", "--allow-empty", "-m", 'Revert "Land T-1.1: Setup"')
    git(repo, "commit", "-q", "--allow-empty", "-m", 'Revert "Revert "Land T-1.1: Setup""')
    code, out = run_json(capsys, "stats", str(repo))
    assert code == 0, out
    items = {i["id"]: i for i in out["items"]}
    adopted = items["T-2.2"]
    assert (adopted["agent"], adopted["landed_by"], adopted["candidates_tried"], adopted["touches"]) == \
        ("codex", "codex", 2, 1)  # B14: credited to the candidate that landed, and sized from the adopt
    assert out["by_agent"]["codex"]["first_try"] == 1 and out["by_agent"]["claude"]["items"] == 3
    assert out["by_size"]["1 file"]["items"] == 2  # T-1.1 and the adopted T-2.2: not "size unknown"
    assert (items["T-2.1"]["lead_time_h"], items["T-2.1"]["wait_h"], items["T-2.1"]["review_wait_h"]) == (5.0, 3.0, 1.0)
    assert (adopted["lead_time_h"], adopted["wait_h"]) == (4.5, 3.5)  # waiting since the landed candidate's adopt
    flow = out["flow"]
    assert flow["lead_time_h"] == {"items": 3, "median": 4.5, "p90": pytest.approx(4.9)}
    assert flow["reopened"] == ["T-1.1"] and flow["reverted"] == ["T-2.1"]  # T-1.1's revert was reverted
    capsys.readouterr()
    assert main(["stats", str(repo)]) == 0
    text = capsys.readouterr().out
    assert "lead time (start to land)" in text and "reverted on the integration branch: T-2.1" in text


# --- one meaning of ok ------------------------------------------------------------------------------------------

def assert_ok_rule(code: int, out: dict) -> None:
    assert out["ok"] is (code == 0), out
    if code:
        assert out["error"]["code"] in ERRORS, out


def test_ok_is_false_with_an_error_whenever_the_exit_isnt_0(repo: Path, mini: Path, capsys):  # noqa: F811
    """Decision 8 (b): a dispatcher needs one rule."""
    seen = {}
    for argv in (["next", str(repo), "--parallel", "0"], ["land", "--dir", str(repo)],
                 ["gate", "HEAD", str(repo), "--require-item"], ["gate", "HEAD", str(repo)],
                 ["drift", str(repo), "--check"]):
        code, out = run_json(capsys, *argv)
        assert_ok_rule(code, out)
        seen[" ".join(a for a in argv if a not in (str(repo), "--dir", "HEAD"))] = (code, out.get("error", {}).get("code"))
    assert seen == {"next --parallel 0": (3, "nothing_ready"), "land": (3, "nothing_ready"),
                    "gate --require-item": (12, "no_item"), "gate": (0, None), "drift --check": (0, None)}
    (mini / "planning/03-requirements.md").write_text("broken", encoding="utf-8")
    code, out = run_json(capsys, "validate", str(mini))
    assert_ok_rule(code, out)
    assert code == 1 and out["error"]["code"] == "invalid" and out["errors"]


def test_a_non_zero_exit_without_an_error_is_reported_as_a_bug(repo: Path, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service, "stats", lambda where: service.Outcome({"schema": 1, "ok": True}, 5))
    code, out = run_json(capsys, "stats", str(repo))
    assert code == 5 and out["ok"] is False and out["error"]["code"] == "internal_error"


def test_a_failed_push_keeps_what_landed(claim: Path, repo: Path, tmp_path: Path, capsys):  # noqa: F811
    work_on(claim, "T-2.1", "src/streak/store.py", "def add(): ...\n")
    git(repo, "remote", "add", "origin", str(tmp_path / "gone.git"))
    code, out = run_json(capsys, "land", "--dir", str(repo), "--push")
    assert code == ERRORS["push_failed"].exits[0] == 11, out
    assert out["ok"] is False and out["error"]["code"] == "push_failed" and out["error"]["landed"] == ["T-2.1"]
    assert [x["id"] for x in out["landed"]] == ["T-2.1"] and out["pushed"] is False
    assert "its land --push again" in out["error"]["message"]
    assert git(repo, "log", "-1", "--format=%s", "main").startswith("Land T-2.1")  # it landed here all the same


# --- JSON and the command line ------------------------------------------------------------------------------------

def test_new_import_and_scaffold_speak_json(tmp_path: Path, capsys, monkeypatch):
    code, out = run_json(capsys, "new", str(tmp_path / "blank"))
    assert code == 0 and out["ok"] and out["profile"] == "lite"
    code, out = run_json(capsys, "import", str(EXAMPLE), "--into", str(tmp_path / "plan"))
    assert code == 0 and out["ok"] and out["validation"]["errors"] == [] and "schema" not in out["validation"]
    code, out = run_json(capsys, "scaffold", str(tmp_path / "plan"), "--out", str(tmp_path / "out"), "--no-git")
    assert code == 0 and out["ok"] and out["files"]
    monkeypatch.setattr(commands, "is_terminal", lambda fd: True)  # even at a terminal, --json never asks

    def ask(prompt: str) -> str:
        raise AssertionError("--json asked a question")
    monkeypatch.setattr("builtins.input", ask)
    code, out = run_json(capsys, "scaffold", str(tmp_path / "plan"), "--out", str(tmp_path / "out"), "--no-git",
                         "--force")
    assert code == 1 and out["ok"] is False and out["error"]["code"] == "aborted" and out["aborted"]


def test_review_schema_with_json_has_the_envelope(capsys):
    code, out = run_json(capsys, "review", "--schema")
    assert code == 0 and out["ok"] and out["reply_schema"]["type"] == "object"


def test_dash_c_is_a_real_change_of_folder(tmp_path: Path, capsys, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    (work / "chat.md").write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    code, out = run_json(capsys, "-C", "work", "import", "chat.md", "--into", "plan")  # every path, the export too
    assert code == 0 and (work / "plan/package.yaml").is_file(), out
    assert Path.cwd() == tmp_path  # a caller in the same process keeps its folder
    code, out = run_json(capsys, "-C", "nowhere", "status")
    assert code == 2 and out["error"]["code"] == "usage" and "nowhere" in out["error"]["message"]


def test_the_stop_hook_doesnt_wait_forever_on_an_open_stdin(monkeypatch):
    read_end, write_end = os.pipe()
    os.write(write_end, b'{"stop_hook_active": ')
    stream = os.fdopen(read_end, encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", stream)
    try:
        started = time.monotonic()
        assert commands._stdin_within(0.3) == '{"stop_hook_active": '  # what came, and the agent can stop
        assert time.monotonic() - started < 5
    finally:
        os.close(write_end)
        time.sleep(0.05)
        stream.close()
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"cwd": "."}'))
    assert commands._stdin_within(0.3) == '{"cwd": "."}'


# --- round 4 leftovers ------------------------------------------------------------------------------------------

def test_a_test_moved_with_plain_mv_is_a_move_not_a_deletion(claim: Path, repo: Path, capsys):  # noqa: F811
    """R1: before it is staged, git sees a deletion and an untracked file; the gate pairs them by content."""
    set_field(repo, "T-2.1", "Touches", "`src/streak/store.py`, `tests/`")
    moved = "tests/test_store_moved.py"
    kept = (claim / TEST).read_bytes()
    os.replace(claim / TEST, claim / moved)
    (claim / moved).write_text("def test_add():\n    pass\n", encoding="utf-8")  # moved and emptied: no move
    inspection = gate.inspect(Package.load(claim), "T-2.1", "main")
    assert sorted((c.status, c.path) for c in inspection.changes) == [("A", moved), ("D", TEST)]
    assert "test_deleted" in [f["kind"] for f in inspection.findings]
    (claim / moved).write_bytes(kept)
    inspection = gate.inspect(Package.load(claim), "T-2.1", "main")
    assert [(c.status, c.path, c.old_path) for c in inspection.changes] == [("R", moved, TEST)]
    assert inspection.findings == []
    code, out = finish(claim, capsys=capsys)  # nor is it a new test that passes on the parent
    assert code == 0 and out["findings"] == [], out.get("error", out)


def test_reordering_touches_isnt_changing_them(claim: Path, capsys):  # noqa: F811
    """R2: the branch's Touches line, compared as a set."""
    path = claim / BACKLOG
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(f"`src/streak/store.py`, `{TEST}`", f"`./{TEST}`, `src/streak/store.py`"),
                    encoding="utf-8", newline="\n")
    code, out = finish(claim, capsys=capsys)
    assert code == 0 and "touches_changed" not in [f["kind"] for f in out.get("findings", [])], out
    assert same(["./src/", "b.py"], ["b.py", "src"]) and not same(["a.py"], ["a.py", "b.py"])
