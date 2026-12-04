"""The rename that ends every atomic write: tried again while Windows refuses it because another process has the
file open, and no longer than a second."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from idea_to_scaffold import backlog, locking, mirror


class Refusing:
    """Stands in for `os.replace`: refuses the first `times` renames, as Windows does while a reader has the file
    open, then renames."""

    def __init__(self, times: int, error: type[OSError] = PermissionError) -> None:
        self.left = times
        self.error = error
        self.calls: list[tuple[str, str]] = []
        self.real = os.replace

    def __call__(self, temp, path) -> None:
        self.calls.append((str(temp), str(path)))
        if self.left > 0:
            self.left -= 1
            raise self.error(13, "The process cannot access the file because it is being used by another process")
        self.real(temp, path)


@pytest.fixture
def pauses(monkeypatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(locking.time, "sleep", slept.append)
    return slept


def _pair(tmp_path: Path) -> tuple[Path, Path]:
    temp, path = tmp_path / ".state.tmp", tmp_path / "state"
    temp.write_text("new")
    path.write_text("old")
    return temp, path


def test_a_rename_that_works_is_made_once_without_waiting(tmp_path, monkeypatch, pauses):
    refusing = Refusing(0)
    monkeypatch.setattr(locking.os, "replace", refusing)
    temp, path = _pair(tmp_path)
    locking.replace(temp, path)
    assert path.read_text() == "new" and not temp.exists()
    assert refusing.calls == [(str(temp), str(path))] and pauses == []


def test_a_rename_refused_while_the_file_is_open_is_tried_again_until_it_works(tmp_path, monkeypatch, pauses):
    refusing = Refusing(3)
    monkeypatch.setattr(locking.os, "replace", refusing)
    temp, path = _pair(tmp_path)
    locking.replace(temp, path)
    assert path.read_text() == "new" and len(refusing.calls) == 4
    assert pauses == [0.05, 0.05, 0.05]


def test_the_last_try_is_the_twentieth_and_it_can_still_work(tmp_path, monkeypatch, pauses):
    refusing = Refusing(19)
    monkeypatch.setattr(locking.os, "replace", refusing)
    temp, path = _pair(tmp_path)
    locking.replace(temp, path)
    assert path.read_text() == "new" and len(refusing.calls) == 20 and len(pauses) == 19


def test_a_rename_refused_twenty_times_raises_and_leaves_the_file_as_it_was(tmp_path, monkeypatch, pauses):
    refusing = Refusing(20)
    monkeypatch.setattr(locking.os, "replace", refusing)
    temp, path = _pair(tmp_path)
    with pytest.raises(PermissionError):
        locking.replace(temp, path)
    assert path.read_text() == "old" and len(refusing.calls) == 20
    assert len(pauses) == 19 and sum(pauses) < 1.0  # it waits between tries, not after the last, under a second in all


def test_any_other_failure_is_not_tried_again(tmp_path, monkeypatch, pauses):
    refusing = Refusing(5, FileNotFoundError)
    monkeypatch.setattr(locking.os, "replace", refusing)
    temp, path = _pair(tmp_path)
    with pytest.raises(FileNotFoundError):
        locking.replace(temp, path)
    assert len(refusing.calls) == 1 and pauses == []


def test_the_numbers_the_rename_works_with():
    assert locking.REPLACE_TRIES == 20 and locking.REPLACE_PAUSE == 0.05


# --- every atomic write goes through it ------------------------------------------------------------------------------

def test_a_state_file_is_written_through_a_refused_rename_and_leaves_no_temp_file(tmp_path, monkeypatch, pauses):
    refusing = Refusing(2)
    monkeypatch.setattr(locking.os, "replace", refusing)
    locking.write_json(tmp_path / "claims.json", {"a": 1})
    assert (tmp_path / "claims.json").read_text() == '{\n  "a": 1\n}\n' and len(refusing.calls) == 3
    assert sorted(p.name for p in tmp_path.iterdir()) == ["claims.json"]


def test_a_state_file_that_cant_be_renamed_raises_and_leaves_no_temp_file(tmp_path, monkeypatch, pauses):
    monkeypatch.setattr(locking.os, "replace", Refusing(99))
    with pytest.raises(PermissionError):
        locking.write_json(tmp_path / "claims.json", {"a": 1})
    assert list(tmp_path.iterdir()) == []


def test_the_backlog_is_written_through_a_refused_rename(tmp_path, monkeypatch, pauses):
    """What failed on Windows: one `its start` of twelve at once lost the rename to another's reader and exited 1."""
    refusing = Refusing(2)
    monkeypatch.setattr(locking.os, "replace", refusing)
    path = tmp_path / "07-backlog.md"
    path.write_text("old")
    backlog._atomic_write(path, "### T-1.1\n- **Status:** in-progress")
    assert path.read_text() == "### T-1.1\n- **Status:** in-progress" and len(refusing.calls) == 3
    assert sorted(p.name for p in tmp_path.iterdir()) == ["07-backlog.md"]


def test_a_backlog_that_cant_be_renamed_raises_keeps_the_old_text_and_leaves_no_temp_file(tmp_path, monkeypatch, pauses):
    monkeypatch.setattr(locking.os, "replace", Refusing(99))
    path = tmp_path / "07-backlog.md"
    path.write_text("old")
    with pytest.raises(PermissionError):
        backlog._atomic_write(path, "new")
    assert path.read_text() == "old" and sorted(p.name for p in tmp_path.iterdir()) == ["07-backlog.md"]


def test_the_backlog_mirror_is_written_through_a_refused_rename(tmp_path, monkeypatch, pauses):
    refusing = Refusing(2)
    monkeypatch.setattr(locking.os, "replace", refusing)
    monkeypatch.setattr(mirror, "backlog_payload", lambda pkg: {"items": []})

    class Pkg:
        def path_of(self, name: str) -> Path:
            return tmp_path / "backlog.json"
    assert mirror.write_backlog_json(Pkg()) == tmp_path / "backlog.json"  # type: ignore[arg-type]
    assert (tmp_path / "backlog.json").read_text() == '{\n  "items": []\n}\n' and len(refusing.calls) == 3
