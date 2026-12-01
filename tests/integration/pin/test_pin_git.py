"""The pin against real git, a real install record and a real scaffold (R17)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from idea_to_scaffold import __version__, pin
from idea_to_scaffold import scaffold as sc
from idea_to_scaffold import upgrade as up

SHA = "0123456789abcdef0123456789abcdef01234567"


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _asker(cwd: Path):
    def git(*args: str) -> str | None:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else None
    return git


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A clone of a repository at `…/rhagan9202/idea-to-scaffold.git`, one commit, pushed."""
    origin = tmp_path / "rhagan9202" / "idea-to-scaffold.git"
    origin.mkdir(parents=True)
    _git(origin, "init", "-q", "--bare", "-b", "main")
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "a.py").write_text("a = 1\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "one")
    _git(work, "remote", "add", "origin", origin.as_posix())
    _git(work, "push", "-q", "-u", "origin", "main")
    return work


def test_r17_a_pushed_clean_checkout_pins_its_head(checkout):
    assert pin.checkout_commit(_asker(checkout), up.ITS_REPO) == _git(checkout, "rev-parse", "HEAD")


def test_r17_an_untracked_file_does_not_unpin_a_checkout(checkout):
    (checkout / "notes.txt").write_text("scratch\n")
    assert pin.checkout_commit(_asker(checkout), up.ITS_REPO) == _git(checkout, "rev-parse", "HEAD")


def test_r17_a_checkout_with_a_changed_file_gives_no_pin(checkout):
    (checkout / "a.py").write_text("a = 2\n")
    assert pin.checkout_commit(_asker(checkout), up.ITS_REPO) is None


def test_r17_a_commit_that_was_never_pushed_gives_no_pin(checkout):
    (checkout / "a.py").write_text("a = 2\n")
    _git(checkout, "commit", "-qam", "two")
    assert pin.checkout_commit(_asker(checkout), up.ITS_REPO) is None
    _git(checkout, "push", "-q")
    assert pin.checkout_commit(_asker(checkout), up.ITS_REPO) == _git(checkout, "rev-parse", "HEAD")


def test_r17_a_checkout_of_another_repository_gives_no_pin(checkout):
    assert pin.checkout_commit(_asker(checkout), "https://github.com/rhagan9202/other") is None


def test_r17_a_folder_that_is_no_checkout_gives_no_pin(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert pin.checkout_commit(_asker(tmp_path), up.ITS_REPO) is None


@pytest.fixture
def install(tmp_path, monkeypatch):
    """A fake install of `its` that `importlib.metadata` reads for real: `install(version, direct_url)`."""
    def make(version: str, direct_url: str | None) -> None:
        info = tmp_path / "site" / f"its_fake_dist-{version}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: its-fake-dist\nVersion: {version}\n")
        if direct_url is not None:
            (info / "direct_url.json").write_text(direct_url)
        monkeypatch.syspath_prepend(str(tmp_path / "site"))
        monkeypatch.setattr(up, "DISTRIBUTION", "its-fake-dist")
        monkeypatch.setattr(sc, "DISTRIBUTION", "its-fake-dist")
    return make


GIT_INSTALL = json.dumps({"url": up.ITS_REPO, "vcs_info": {"vcs": "git", "requested_revision": "v0.9.0b1",
                                                            "commit_id": SHA}})


def test_r17_the_running_its_installed_from_a_tag_knows_its_commit(install):
    install(__version__, GIT_INSTALL)
    assert sc._its_commit() == SHA
    assert sc._its_release() is None  # the commit is the pin, so no tag is offered beside it


def test_r17_the_running_its_installed_from_a_wheel_knows_its_tag(install, monkeypatch):
    install(__version__, None)
    monkeypatch.setattr(pin, "checkout_commit", lambda git, repo: None)  # these tests run from a checkout
    assert sc._its_commit() is None
    assert sc._its_release() == f"v{__version__}"


def test_r17_an_its_that_is_not_installed_has_no_tag(monkeypatch):
    monkeypatch.setattr(up, "DISTRIBUTION", "its-no-such-distribution")
    monkeypatch.setattr(sc, "DISTRIBUTION", "its-no-such-distribution")
    assert sc._its_release() is None


def test_r17_the_running_its_asks_git_about_its_own_checkout(monkeypatch):
    monkeypatch.setattr(up, "DISTRIBUTION", "its-no-such-distribution")
    asked: list[tuple[str, str | None, str | None]] = []
    ran: list[Path] = []
    real = sc.gitx.run

    def run(cwd, *args, **kwargs):
        ran.append(Path(cwd))
        return real(cwd, *args, **kwargs)

    def checkout_commit(git, repo):
        asked.append((repo, git("--version"), git("no-such-git-command")))
        return "from-the-checkout"
    monkeypatch.setattr(sc.gitx, "run", run)
    monkeypatch.setattr(pin, "checkout_commit", checkout_commit)
    assert sc._its_commit() == "from-the-checkout"
    (repo, version, failed), = asked
    assert repo == up.ITS_REPO and failed is None  # a git command that fails is None, not an error
    assert version is not None and version.startswith("git version") and version == version.strip()
    assert ran == [Path(sc.__file__).resolve().parent] * 2  # in the folder its own code is in


def test_r17_git_that_cannot_be_run_gives_no_pin(monkeypatch):
    monkeypatch.setattr(up, "DISTRIBUTION", "its-no-such-distribution")

    def broken(*args, **kwargs):
        raise OSError("git isn't on PATH")
    monkeypatch.setattr(sc.gitx, "run", broken)
    assert sc._its_commit() is None


def test_r17_a_new_scaffolds_ci_installs_the_its_that_scaffolded_it(plan, tmp_path, install):
    """End to end: `its` installed from the tag v0.9.0b1 scaffolds a repository, and every workflow that installs
    `its` installs that tag's commit."""
    install(__version__, GIT_INSTALL)
    result = sc.scaffold(plan, tmp_path / "out")
    source = f'uvx --from "git+{up.ITS_REPO}@{SHA}" its '
    for name in ("ci.yml", "its-gate.yml"):
        text = (result.path / ".github/workflows" / name).read_text(encoding="utf-8")
        runs = [line for line in text.splitlines() if "uvx --from" in line]
        assert runs and all(source in line for line in runs), name
    assert not any("unpinned" in w for w in result.warnings)
