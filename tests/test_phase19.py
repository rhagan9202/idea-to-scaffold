"""Phase 19: the round 6 correctness fixes."""

from __future__ import annotations

from pathlib import Path

from .test_landing import git_identity, remote, repo  # noqa: F401 - fixtures
from .test_loop import NEEDS, finish, stored
from .test_parallel import run_json


def test_an_items_own_stored_held_out_failure_is_the_items_not_mains(repo: Path, capsys):  # noqa: F811
    """Round 6 B1: the base check ran the landing item's own held-out tests on main, so its failure read as
    `base_failing`, the queue stopped, and the retry brief was refused."""
    stored(repo, capsys, {"T-2.1/test_store_held_out.py": NEEDS.format(name="nowhere"),
                          "T-2.2/test_streak_held_out.py": NEEDS.format(name="streak")})
    finish(repo, "T-2.2", "src/streak/streak.py", capsys)
    assert run_json(capsys, "land", "T-2.2", "--dir", str(repo))[0] == 0  # main now has held-out tests that run
    finish(repo, "T-2.1", "src/streak/store.py", capsys)
    code, out = run_json(capsys, "land", "--dir", str(repo))
    skip = out["skipped"][0]
    assert code == 7 and skip["reason"] == "check_failed" and skip["held_out_failed"] == ["T-2.1"], out
    code, out = run_json(capsys, "brief", "--retry", "T-2.1", str(repo))
    assert code == 0, out  # a failed attempt of the item's own, so there is a retry


def test_status_watch_runs_without_json(repo: Path, capsys, monkeypatch):  # noqa: F811
    """Round 6 B2: the human view of `its status --watch` passed sys.stdout where a file descriptor goes, and
    crashed on the first reading."""
    from idea_to_scaffold import service
    from idea_to_scaffold.cli import main

    def once(pkg, read, show, **kwargs):
        show(read(False))
        return 0

    monkeypatch.setattr(service, "watch_status", once)
    capsys.readouterr()
    assert main(["status", str(repo), "--watch", "--interval", "1"]) == 0
    out = capsys.readouterr().out
    assert "watching every 1 s" in out
