"""R16: `its upgrade` through the command line, and its machine-facing parts against real git and real processes."""
from __future__ import annotations

import functools
import json
import subprocess
import sys
from pathlib import Path

import pytest

from idea_to_scaffold import __version__, service
from idea_to_scaffold import upgrade as up
from idea_to_scaffold.cli import main
from idea_to_scaffold.upgrade import parse_version as parse

SPEC = f"git+{up.ITS_REPO}@v9.0.0"
UV = ["uv", "tool", "install", "--force", SPEC]
TAGS = "1\trefs/tags/v0.1.0\n2\trefs/tags/v9.0.0\n"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                    "-c", "tag.gpgsign=false", *args], cwd=repo, check=True, capture_output=True)


# --- the real git, installer and environment ---------------------------------------------------------------------

def test_r16_release_tags_are_read_from_a_real_repository(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "f").write_text("x")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "commit", "-qm", "one")
    _git(tmp_path, "tag", "v0.9.0b1")                       # lightweight
    _git(tmp_path, "tag", "-a", "v0.9.0", "-m", "its 0.9.0")  # annotated: listed twice, once peeled
    _git(tmp_path, "tag", "nightly")
    listing = up.remote_tags(str(tmp_path))
    assert [v.tag for v in up.release_tags(listing)] == ["v0.9.0b1", "v0.9.0"]


def test_r16_a_repository_that_cannot_be_read_is_an_oserror(tmp_path):
    with pytest.raises(OSError) as err:
        up.remote_tags(str(tmp_path / "missing"))
    assert "missing" in str(err.value)


def test_r16_a_git_that_gives_no_answer_is_an_oserror(tmp_path, monkeypatch):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(OSError, match=r"no answer in 0\.5 s"):
        up.remote_tags(str(tmp_path), timeout=0.5)


def test_r16_git_is_never_left_waiting_for_a_password(tmp_path, monkeypatch):
    seen = {}
    real = subprocess.run

    def spy(command, **kwargs):
        seen.update(env=kwargs["env"], command=command, timeout=kwargs["timeout"])
        return real(command, **kwargs)
    _git(tmp_path, "init", "-q")
    monkeypatch.setattr(subprocess, "run", spy)
    assert up.remote_tags(str(tmp_path)) == ""
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0" and seen["env"]["PATH"]
    assert seen["command"] == ["git", "ls-remote", "--tags", str(tmp_path)] and seen["timeout"] == 30.0


def test_r16_the_installer_runs_and_its_output_comes_back():
    code, output = up.run([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"])
    assert code == 0 and output.split() == ["out", "err"]
    code, output = up.run([sys.executable, "-c", "import sys; sys.exit('no such tag')"])
    assert (code, output) == (1, "no such tag")


def test_r16_a_missing_installer_is_exit_127():
    assert up.run(["its-no-such-installer", "install"]) == (127, "its-no-such-installer isn't on PATH")


def test_r16_install_markers_are_looked_for_at_the_top_of_the_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert up.environment_has("uv-receipt.toml") is False
    (tmp_path / "uv-receipt.toml").write_text("")
    (tmp_path / "pipx_metadata.json").mkdir()  # a folder isn't the marker
    assert up.environment_has("uv-receipt.toml") is True and up.environment_has("pipx_metadata.json") is False


def test_r16_an_install_is_read_for_its_direct_url(tmp_path, monkeypatch):
    info = tmp_path / "its_fake_dist-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: its-fake-dist\nVersion: 1.0\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(up, "DISTRIBUTION", "its-fake-dist")
    assert up.installed_direct_url() is None  # installed, with no record: from an index or a wheel
    (info / "direct_url.json").write_text('{"url": "file:///src", "dir_info": {"editable": true}}')
    assert up.detect_install(up.installed_direct_url(), lambda name: False) == "editable"
    monkeypatch.setattr(up, "DISTRIBUTION", "its-no-such-distribution")
    assert up.installed_direct_url() is None


def test_r16_the_distribution_read_is_its_own():
    assert up.DISTRIBUTION == "idea-to-scaffold"
    up.installed_direct_url()  # this test run's own install, whatever it is: it must be readable


# --- the command line --------------------------------------------------------------------------------------------

@pytest.fixture
def machine(monkeypatch):
    """`its upgrade` with a fake machine: `set(...)` changes it, `ran` lists the install commands."""
    state = {"tags": TAGS, "direct_url": None, "markers": ("uv-receipt.toml",), "result": (0, ""), "replace": True}
    ran: list[list[str]] = []

    def tags() -> str:
        if isinstance(state["tags"], Exception):
            raise state["tags"]
        return state["tags"]

    def runner(command):
        ran.append(command)
        return state["result"]
    monkeypatch.setattr(service, "upgrade_its", functools.partial(
        up.upgrade, tags=tags, direct_url=lambda: state["direct_url"], exists=lambda n: n in state["markers"],
        runner=runner, can_replace=lambda: state["replace"], python="/py"))
    state["ran"] = ran
    return state


def _json(capsys, *argv: str) -> tuple[int, dict]:
    capsys.readouterr()
    code = main(["upgrade", *argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def _text(capsys, *argv: str) -> tuple[int, str, str]:
    capsys.readouterr()
    code = main(["upgrade", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_r16_its_upgrade_installs_the_newest_release(machine, capsys):
    code, out, _ = _text(capsys)
    assert code == 0 and machine["ran"] == [UV]
    assert out == f"upgraded its {__version__} to v9.0.0 (uv tool install --force {SPEC})\n"


def test_r16_its_upgrade_json(machine, capsys):
    code, out = _json(capsys)
    assert code == 0 and out == {
        "schema": 1, "ok": True, "current": __version__, "latest": "v9.0.0", "target": "v9.0.0",
        "up_to_date": False, "install": "uv-tool", "command": UV, "upgraded": True, "manual": False}


def test_r16_check_says_what_would_run(machine, capsys):
    code, out, _ = _text(capsys, "--check")
    assert code == 0 and machine["ran"] == []
    assert out == (f"its {__version__} can move to v9.0.0: run `its upgrade`, or\n"
                   f"  uv tool install --force {SPEC}\n")


def test_r16_up_to_date_says_so(machine, capsys):
    machine["tags"] = f"1\trefs/tags/v{__version__}\n"
    code, out, _ = _text(capsys)
    assert code == 0 and machine["ran"] == []
    assert out == f"its {__version__} is up to date (the newest release is v{__version__})\n"


def test_r16_to_and_pre_are_passed_on(machine, capsys):
    code, out = _json(capsys, "--check", "--to", "v0.1.0")
    assert code == 0 and (out["target"], out["latest"]) == ("v0.1.0", "v9.0.0")
    machine["tags"] = "1\trefs/tags/v0.1.0\n2\trefs/tags/v99.0.0rc1\n"
    final = parse(__version__).is_pre is False
    code, out = _json(capsys, "--check")
    assert out["target"] == ("v0.1.0" if final else "v99.0.0rc1")
    code, out = _json(capsys, "--check", "--pre")
    assert code == 0 and out["target"] == "v99.0.0rc1"


def test_r16_where_its_cannot_replace_itself_the_command_is_printed(machine, capsys):
    machine["replace"] = False
    code, out, _ = _text(capsys)
    assert code == 0 and machine["ran"] == []
    assert out == (f"its {__version__} can move to v9.0.0, but can't replace itself while it runs here. Run:\n"
                   f"  uv tool install --force {SPEC}\n")


def test_r16_an_editable_install_is_told_to_use_git(machine, capsys):
    machine["direct_url"] = json.dumps({"url": "file:///src", "dir_info": {"editable": True}})
    code, out, _ = _text(capsys, "--check")
    assert code == 0 and out == (f"its {__version__} can move to v9.0.0; this is an editable install (a checkout), "
                                 "so update it with git:\n  git fetch --tags && git checkout v9.0.0\n")
    code, out = _json(capsys)
    assert code == 1 and out["ok"] is False and machine["ran"] == []
    assert out["error"]["code"] == "editable_install" and out["error"]["target"] == "v9.0.0"


def test_r16_unreadable_releases_exit_11(machine, capsys):
    machine["tags"] = OSError("could not resolve host: github.com")
    code, out = _json(capsys)
    assert code == 11 and out["error"]["code"] == "upgrade_unreachable"
    code, _, err = _text(capsys)
    assert code == 11 and "could not resolve host: github.com" in err


def test_r16_no_release_exits_1(machine, capsys):
    machine["tags"] = ""
    code, out = _json(capsys)
    assert code == 1 and out["error"]["code"] == "no_release"
    machine["tags"] = TAGS
    code, out = _json(capsys, "--to", "v5")
    assert code == 1 and out["error"] == {"code": "no_release",
                                          "message": "v5 isn't a release; the releases are v0.1.0, v9.0.0"}


def test_r16_a_failed_installer_exits_1_with_its_output(machine, capsys):
    machine["result"] = (2, "error: tag not found")
    code, out = _json(capsys)
    assert code == 1 and out["error"] == {
        "code": "upgrade_failed", "message": f"uv tool install --force {SPEC} exited 2", "command": UV,
        "output": "error: tag not found"}


def test_r16_upgrade_is_listed_under_maintain(capsys):
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "upgrade" in out[out.index("maintain:"):] and "move this install of its to the newest release" in out


def test_r16_the_real_service_is_wired_to_the_real_machine():
    """Without the fake: the service's upgrade is `upgrade.upgrade`, whose defaults are the real git and installer."""
    assert service.upgrade_its is up.upgrade
    defaults = up.upgrade.__kwdefaults__
    assert (defaults["tags"], defaults["runner"], defaults["direct_url"], defaults["exists"], defaults["can_replace"],
            defaults["python"]) == (up.remote_tags, up.run, up.installed_direct_url, up.environment_has,
                                    up.replaces_itself_while_running, sys.executable)
