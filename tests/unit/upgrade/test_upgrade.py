"""R16: one command upgrades `its` to the newest release (idea_to_scaffold.upgrade), with no git and no installer."""
from __future__ import annotations

import dataclasses
import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.contract import EXIT_ERROR, EXIT_RETRY, SCHEMA, WorkError
from idea_to_scaffold.upgrade import (
    ITS_REPO,
    Plan,
    Version,
    choose,
    command_text,
    detect_install,
    install_command,
    make_plan,
    parse_version,
    release_tags,
    replaces_itself_while_running,
    upgrade,
)

# --- versions ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("0.9.0b1", (0, 9, 0, "b", 1)), ("v0.9.0b1", (0, 9, 0, "b", 1)), ("1.0.0", (1, 0, 0, "", 0)),
    ("v1.2", (1, 2, 0, "", 0)), ("2.10.3rc2", (2, 10, 3, "rc", 2)), ("1.0.0a12", (1, 0, 0, "a", 12)),
])
def test_r16_a_release_version_is_parsed(text, expected):
    v = parse_version(text)
    assert v is not None and (v.major, v.minor, v.patch, v.pre, v.pre_number) == expected


@pytest.mark.parametrize("text", ["", "v", "1", "1.0.0.0", "1.0.0-beta", "1.0.0b", "1.0.0dev1", "1.0.0+local",
                                  "x1.0.0", "1.0.0rc1x", "v1.0.0\n", " 1.0.0", "1.a.0", "nightly", "１.０.０"])
def test_r16_anything_else_is_not_a_release_version(text):
    assert parse_version(text) is None


def test_r16_versions_order_as_releases_do():
    order = ["0.9.0a1", "0.9.0a2", "0.9.0b1", "0.9.0b2", "0.9.0rc1", "0.9.0", "0.9.1", "0.10.0b1", "0.10.0", "1.0.0"]
    parsed = [parse_version(t) for t in order]
    assert sorted(reversed(parsed), key=lambda v: v.key) == parsed
    assert len({v.key for v in parsed}) == len(order)


def test_r16_a_version_prints_as_its_tag_and_its_number():
    v = parse_version("v0.9.0b1")
    assert (v.tag, v.number, v.is_pre) == ("v0.9.0b1", "0.9.0b1", True)
    final = parse_version("1.2")
    assert (final.tag, final.number, final.is_pre) == ("v1.2.0", "1.2.0", False)


_versions = st.builds(Version, st.integers(0, 30), st.integers(0, 30), st.integers(0, 30),
                      st.sampled_from(["", "a", "b", "rc"]), st.integers(0, 30)).map(
    lambda v: v if v.pre else dataclasses.replace(v, pre_number=0))


@given(_versions)
def test_r16_a_version_survives_its_own_tag(v):
    assert parse_version(v.tag) == v and parse_version(v.number) == v


@given(_versions, _versions)
def test_r16_a_pre_release_sorts_before_its_final_and_after_everything_older(a, b):
    if (a.major, a.minor, a.patch) < (b.major, b.minor, b.patch):
        assert a.key < b.key
    if (a.major, a.minor, a.patch) == (b.major, b.minor, b.patch) and a.is_pre and not b.is_pre:
        assert a.key < b.key


# --- the tags a remote has -----------------------------------------------------------------------------------------

LS_REMOTE = ("1111\trefs/tags/v0.9.0b1\n"
             "2222\trefs/tags/v0.9.0b1^{}\n"       # an annotated tag's commit: the same release
             "3333\trefs/tags/v0.9.0\n"
             "4444\trefs/tags/nightly\n"            # not a release
             "5555\trefs/tags/0.8.0\n"              # no v: not one of ours
             "6666\trefs/heads/v9.9.9\n"            # a branch, whatever its name
             "7777\trefs/tags/v1.0.0rc1\n"
             "\n")


def test_r16_release_tags_are_read_from_ls_remote_oldest_first():
    assert [v.tag for v in release_tags(LS_REMOTE)] == ["v0.9.0b1", "v0.9.0", "v1.0.0rc1"]


def test_r16_a_v_tag_that_is_not_a_release_or_not_spelled_in_full_is_left_out():
    """`v1.2` parses as 1.2.0, but the tag to install would be `v1.2.0`, which doesn't exist: only exact tags count."""
    listing = "1\trefs/tags/vnext\n2\trefs/tags/v1.2\n3\trefs/tags/v1.2.0\n4\trefs/tags/v01.3.0\n"
    assert [v.tag for v in release_tags(listing)] == ["v1.2.0"]


def test_r16_a_final_version_needs_no_pre_release_fields():
    assert Version(1, 0, 0) == parse_version("1.0.0") and Version(1, 0, 0).number == "1.0.0"


def test_r16_no_tags_is_no_releases():
    assert release_tags("") == [] and release_tags("abc\trefs/heads/main\n") == []


@given(st.text(max_size=200))
def test_r16_release_tags_never_raises_and_only_returns_v_tags(text):
    for v in release_tags(text):
        assert f"refs/tags/{v.tag}" in text


# --- which release to move to -------------------------------------------------------------------------------------

def _v(*texts: str) -> list[Version]:
    return [parse_version(t) for t in texts]


def test_r16_the_newest_final_release_is_chosen():
    assert choose(parse_version("0.9.0"), _v("0.9.0", "1.0.0", "1.1.0rc1", "0.9.5"), pre=False).tag == "v1.0.0"


def test_r16_a_pre_release_install_follows_pre_releases():
    assert choose(parse_version("0.9.0b1"), _v("0.9.0b1", "0.9.0b2", "0.8.0"), pre=False).tag == "v0.9.0b2"


def test_r16_pre_asks_for_pre_releases_from_a_final_install():
    available = _v("1.0.0", "1.1.0rc1")
    assert choose(parse_version("1.0.0"), available, pre=False).tag == "v1.0.0"
    assert choose(parse_version("1.0.0"), available, pre=True).tag == "v1.1.0rc1"


def test_r16_an_unknown_current_version_follows_final_releases_only():
    assert choose(None, _v("1.0.0", "1.1.0rc1"), pre=False).tag == "v1.0.0"


def test_r16_only_pre_releases_and_a_final_install_chooses_nothing():
    assert choose(parse_version("1.0.0"), _v("1.1.0b1"), pre=False) is None
    assert choose(None, [], pre=True) is None


# --- how this its was installed -------------------------------------------------------------------------------------

def _exists(*present: str):
    return lambda name: name in present


def test_r16_a_uv_tool_install_is_recognised_by_its_receipt():
    assert detect_install(None, _exists("uv-receipt.toml")) == "uv-tool"


def test_r16_a_pipx_install_is_recognised_by_its_metadata():
    assert detect_install(None, _exists("pipx_metadata.json")) == "pipx"


def test_r16_anything_else_is_a_pip_install():
    assert detect_install(None, _exists()) == "pip"
    assert detect_install(json.dumps({"url": "https://x", "vcs_info": {"commit_id": "abc"}}), _exists()) == "pip"


@pytest.mark.parametrize("marker", ["uv-receipt.toml", "pipx_metadata.json", None])
def test_r16_an_editable_install_wins_over_where_it_lives(marker):
    direct = json.dumps({"url": "file:///src/its", "dir_info": {"editable": True}})
    assert detect_install(direct, _exists(*([marker] if marker else []))) == "editable"


@pytest.mark.parametrize("direct", ["not json", "[]", '{"dir_info": []}', '{"dir_info": {"editable": false}}',
                                    '{"dir_info": {"editable": "yes"}}', "null"])
def test_r16_an_unreadable_or_non_editable_record_is_not_editable(direct):
    assert detect_install(direct, _exists()) == "pip"


def test_r16_each_installer_gets_one_command_for_the_tag():
    spec = f"git+{ITS_REPO}@v1.0.0"
    assert install_command("uv-tool", "v1.0.0", "/py") == ["uv", "tool", "install", "--force", spec]
    assert install_command("pipx", "v1.0.0", "/py") == ["pipx", "install", "--force", spec]
    assert install_command("pip", "v1.0.0", "/py") == ["/py", "-m", "pip", "install", "--upgrade", spec]


def test_r16_an_editable_install_has_no_command():
    with pytest.raises(ValueError, match="editable"):
        install_command("editable", "v1.0.0", "/py")


# --- the plan --------------------------------------------------------------------------------------------------------

def _plan(current="0.9.0b1", tags=LS_REMOTE, kind="uv-tool", **kwargs) -> Plan:
    return make_plan(current, tags, kind, python="/py", **{"to": None, "pre": False, **kwargs})


def test_r16_a_newer_release_is_planned_with_its_command():
    plan = _plan()
    assert (plan.current, plan.target, plan.up_to_date) == ("0.9.0b1", "v1.0.0rc1", False)
    assert plan.command == ["uv", "tool", "install", "--force", f"git+{ITS_REPO}@v1.0.0rc1"]
    assert plan.latest == "v1.0.0rc1"


def test_r16_the_newest_release_installed_is_up_to_date_with_no_command():
    plan = _plan(current="1.0.0rc1")
    assert plan.up_to_date and plan.command is None and plan.target == "v1.0.0rc1"


def test_r16_an_install_newer_than_every_release_is_up_to_date():
    plan = _plan(current="2.0.0")
    assert plan.up_to_date and plan.command is None and plan.target == "v0.9.0"


def test_r16_to_names_the_release_even_an_older_one():
    plan = _plan(current="0.9.0", to="v0.9.0b1", kind="pip")
    assert (plan.target, plan.up_to_date) == ("v0.9.0b1", False)
    assert plan.command == ["/py", "-m", "pip", "install", "--upgrade", f"git+{ITS_REPO}@v0.9.0b1"]
    assert plan.latest == "v0.9.0"


def test_r16_to_accepts_the_number_without_the_v():
    assert _plan(to="0.9.0").target == "v0.9.0"


def test_r16_to_the_installed_release_is_up_to_date():
    plan = _plan(current="0.9.0", to="v0.9.0")
    assert plan.up_to_date and plan.command is None


@pytest.mark.parametrize("to", ["v3.0.0", "nightly", "main"])
def test_r16_to_a_tag_that_is_not_a_release_is_refused(to):
    with pytest.raises(LookupError) as err:
        _plan(to=to)
    assert to in str(err.value) and "v0.9.0b1, v0.9.0, v1.0.0rc1" in str(err.value)


def test_r16_no_release_to_choose_is_refused():
    with pytest.raises(LookupError, match="no release"):
        _plan(tags="")
    with pytest.raises(LookupError, match="only pre-releases.*--pre"):
        _plan(current="1.0.0", tags="1\trefs/tags/v1.1.0b1\n")


def test_r16_an_editable_install_is_planned_without_a_command():
    plan = _plan(kind="editable")
    assert (plan.target, plan.up_to_date, plan.command, plan.install) == ("v1.0.0rc1", False, None, "editable")


def test_r16_a_development_version_is_never_up_to_date():
    """`0.9.0b1.dev3` isn't a release: the plan moves it to the newest final release."""
    plan = _plan(current="0.9.1.dev3+g123")
    assert (plan.current, plan.target, plan.up_to_date) == ("0.9.1.dev3+g123", "v0.9.0", False)


def test_r16_the_plan_is_what_the_json_shows():
    assert _plan().to_dict() == {
        "current": "0.9.0b1", "latest": "v1.0.0rc1", "target": "v1.0.0rc1", "up_to_date": False,
        "install": "uv-tool", "command": ["uv", "tool", "install", "--force", f"git+{ITS_REPO}@v1.0.0rc1"]}


def test_r16_plans_and_versions_are_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        _plan().target = "v9"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        parse_version("1.0.0").major = 2  # type: ignore[misc,union-attr]


# --- carrying the plan out ---------------------------------------------------------------------------------------

class Machine:
    """A fake of everything `upgrade` needs from the machine, recording the commands it is asked to run."""

    def __init__(self, tags: str | Exception = LS_REMOTE, direct_url: str | None = None, markers=("uv-receipt.toml",),
                 result: tuple[int, str] = (0, "installed"), can_replace: bool = True):
        self.ran: list[list[str]] = []
        self._tags, self._direct_url, self._markers = tags, direct_url, markers
        self._result, self._can_replace = result, can_replace

    def tags(self) -> str:
        if isinstance(self._tags, Exception):
            raise self._tags
        return self._tags

    def runner(self, command: list[str]) -> tuple[int, str]:
        self.ran.append(command)
        return self._result

    def upgrade(self, current: str = "0.9.0b1", **kwargs):
        options = {"check": False, "to": None, "pre": False, **kwargs}
        return upgrade(current, tags=self.tags, direct_url=lambda: self._direct_url,
                       exists=lambda name: name in self._markers, runner=self.runner,
                       can_replace=lambda: self._can_replace, python="/py", **options)


UV = ["uv", "tool", "install", "--force", f"git+{ITS_REPO}@v1.0.0rc1"]
EDITABLE = json.dumps({"url": "file:///src", "dir_info": {"editable": True}})


def test_r16_upgrade_runs_the_one_command_and_reports_it():
    machine = Machine()
    out = machine.upgrade()
    assert machine.ran == [UV]
    assert out == {"schema": SCHEMA, "ok": True, "current": "0.9.0b1", "latest": "v1.0.0rc1", "target": "v1.0.0rc1",
                   "up_to_date": False, "install": "uv-tool", "command": UV, "upgraded": True, "manual": False}


def test_r16_check_plans_without_running_anything():
    machine = Machine()
    out = machine.upgrade(check=True)
    assert machine.ran == []
    assert (out["command"], out["upgraded"], out["manual"], out["ok"]) == (UV, False, False, True)


def test_r16_up_to_date_runs_nothing():
    machine = Machine()
    out = machine.upgrade("1.0.0rc1")
    assert machine.ran == [] and out["up_to_date"] is True and out["upgraded"] is False and out["command"] is None


def test_r16_to_and_pre_reach_the_plan():
    machine = Machine(markers=())
    assert machine.upgrade("1.0.0", to="v0.9.0")["target"] == "v0.9.0"
    assert machine.ran == [["/py", "-m", "pip", "install", "--upgrade", f"git+{ITS_REPO}@v0.9.0"]]
    assert Machine().upgrade("0.8.0", check=True)["target"] == "v0.9.0"
    assert Machine().upgrade("0.8.0", check=True, pre=True)["target"] == "v1.0.0rc1"


def test_r16_unreadable_releases_are_a_retry():
    machine = Machine(tags=OSError("could not resolve host"))
    with pytest.raises(WorkError) as err:
        machine.upgrade()
    assert (err.value.code, err.value.exit_code) == ("upgrade_unreachable", EXIT_RETRY)
    assert "could not resolve host" in err.value.message and ITS_REPO in err.value.message
    assert machine.ran == []


def test_r16_no_release_is_an_error_that_says_why():
    with pytest.raises(WorkError) as err:
        Machine(tags="").upgrade()
    assert (err.value.code, err.value.exit_code) == ("no_release", EXIT_ERROR)
    assert "no release is tagged" in err.value.message
    with pytest.raises(WorkError) as err:
        Machine().upgrade(to="v7.0.0")
    assert err.value.code == "no_release" and "v7.0.0 isn't a release" in err.value.message


def test_r16_an_editable_install_is_refused_with_the_git_command():
    machine = Machine(direct_url=EDITABLE)
    with pytest.raises(WorkError) as err:
        machine.upgrade()
    assert (err.value.code, err.value.exit_code) == ("editable_install", EXIT_ERROR)
    assert "git fetch --tags && git checkout v1.0.0rc1" in err.value.message
    assert err.value.details == {"target": "v1.0.0rc1"} and machine.ran == []


def test_r16_checking_an_editable_install_is_not_an_error():
    out = Machine(direct_url=EDITABLE).upgrade(check=True)
    assert (out["ok"], out["install"], out["command"], out["target"]) == (True, "editable", None, "v1.0.0rc1")


def test_r16_an_up_to_date_editable_install_is_not_an_error():
    assert Machine(direct_url=EDITABLE).upgrade("1.0.0rc1")["up_to_date"] is True


def test_r16_where_its_cannot_replace_itself_the_command_is_left_to_the_person():
    machine = Machine(can_replace=False)
    out = machine.upgrade()
    assert machine.ran == []
    assert (out["manual"], out["upgraded"], out["command"], out["ok"]) == (True, False, UV, True)


def test_r16_a_failed_installer_is_an_error_with_its_output():
    machine = Machine(result=(2, "error: no such tag"))
    with pytest.raises(WorkError) as err:
        machine.upgrade()
    assert (err.value.code, err.value.exit_code) == ("upgrade_failed", EXIT_ERROR)
    assert err.value.message == f"uv tool install --force git+{ITS_REPO}@v1.0.0rc1 exited 2"
    assert err.value.details == {"command": UV, "output": "error: no such tag"}


def test_r16_upgrade_takes_its_options_by_keyword():
    with pytest.raises(TypeError):
        upgrade("0.9.0", False, None, False)  # type: ignore[misc]
    with pytest.raises(TypeError):
        make_plan("0.9.0", "", "pip", None, False, "/py")  # type: ignore[misc]
    with pytest.raises(TypeError):
        choose(None, [], False)  # type: ignore[misc]


def test_r16_a_command_is_shown_as_one_line_for_the_shell_it_runs_in():
    command = ["/opt/my py/python", "-m", "pip", "install", "it's"]
    assert command_text(command, "linux") == "'/opt/my py/python' -m pip install 'it'\"'\"'s'"
    assert command_text(command, "darwin") == command_text(command, "linux")
    assert command_text(["C:\\my py\\python.exe", "-m", "pip"], "win32") == '"C:\\my py\\python.exe" -m pip'


@pytest.mark.parametrize("platform, expected", [("linux", True), ("darwin", True), ("win32", False),
                                                ("cygwin", True)])
def test_r16_only_windows_cannot_replace_a_running_its(platform, expected):
    assert replaces_itself_while_running(platform) is expected
