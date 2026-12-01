"""Which `its` a scaffolded repository's CI installs (idea_to_scaffold.pin), R17."""
from __future__ import annotations

import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.pin import checkout_commit, installed_commit, release_tag, same_repository

REPO = "https://github.com/rhagan9202/idea-to-scaffold"
SHA = "0123456789abcdef0123456789abcdef01234567"
GIT_INSTALL = json.dumps({"url": REPO, "vcs_info": {"vcs": "git", "requested_revision": "v0.9.0b1", "commit_id": SHA}})


def test_r17_an_install_from_a_tag_pins_the_commit_the_tag_named():
    assert installed_commit(GIT_INSTALL) == SHA


@pytest.mark.parametrize("direct_url", [
    None, "",
    "not json",
    "[1, 2]",                                                         # JSON, but not a record
    json.dumps({"url": "file:///src", "dir_info": {"editable": True}}),  # an editable install
    json.dumps({"url": REPO, "vcs_info": "git"}),
    json.dumps({"url": REPO, "vcs_info": {"vcs": "git"}}),
    json.dumps({"url": REPO, "vcs_info": {"commit_id": ""}}),
    json.dumps({"url": REPO, "vcs_info": {"commit_id": 7}}),
])
def test_r17_anything_but_a_record_of_a_git_install_names_no_commit(direct_url):
    assert installed_commit(direct_url) is None


@given(st.text())
def test_r17_no_text_makes_reading_the_record_raise(text):
    assert installed_commit(text) is None or isinstance(installed_commit(text), str)


@given(st.recursive(st.none() | st.booleans() | st.integers() | st.text(),
                    lambda inner: st.lists(inner) | st.dictionaries(st.sampled_from(["vcs_info", "commit_id", "x"]),
                                                                    inner), max_leaves=8))
def test_r17_a_commit_is_only_ever_the_records_own_commit_id(value):
    commit = installed_commit(json.dumps(value))
    if commit is not None:
        assert value["vcs_info"]["commit_id"] == commit and commit != ""


@pytest.mark.parametrize("origin", [
    "https://github.com/rhagan9202/idea-to-scaffold",
    "https://github.com/rhagan9202/idea-to-scaffold.git",
    "https://github.com/rhagan9202/idea-to-scaffold/",
    "git@github.com:rhagan9202/idea-to-scaffold.git",
    "ssh://git@github.com/rhagan9202/idea-to-scaffold",
])
def test_r17_the_repository_is_recognised_however_its_remote_is_written(origin):
    assert same_repository(origin, REPO)


@pytest.mark.parametrize("origin", [
    "",
    "https://github.com/someone/idea-to-scaffold",          # a fork
    "https://github.com/rhagan9202/idea-to-scaffold-fork",
    "https://github.com/rhagan9202/other",
    "https://github.com/xrhagan9202/idea-to-scaffold",
    "rhagan9202/idea-to-scaffold",                          # no host before it
])
def test_r17_another_repository_is_not_this_one(origin):
    assert not same_repository(origin, REPO)


class Checkout:
    """A fake git: answers by the command's first word, and records what was asked."""

    def __init__(self, **answers: str | None):
        self.answers = {"remote": REPO + ".git", "status": "", "rev-parse": SHA, "branch": "  origin/main", **answers}
        self.asked: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> str | None:
        self.asked.append(args)
        return self.answers[args[0]]


def test_r17_a_clean_pushed_checkout_pins_its_head():
    git = Checkout()
    assert checkout_commit(git, REPO) == SHA
    assert git.asked == [("remote", "get-url", "origin"), ("status", "--porcelain", "--untracked-files=no"),
                         ("rev-parse", "HEAD"), ("branch", "-r", "--contains", SHA)]


@pytest.mark.parametrize("answers, asked", [
    ({"remote": None}, 1),                                        # not a checkout, or no origin
    ({"remote": "https://github.com/someone/fork.git"}, 1),      # a fork: CI couldn't install its commit from REPO
    ({"status": " M src/idea_to_scaffold/gate.py"}, 2),          # changed files: the commit isn't what runs
    ({"status": None}, 2),                                        # git couldn't say
    ({"rev-parse": None}, 3),                                     # no commit yet
    ({"rev-parse": ""}, 3),
    ({"branch": ""}, 4),                                          # the commit was never pushed
    ({"branch": None}, 4),
])
def test_r17_a_checkout_ci_could_not_install_gives_no_pin(answers, asked):
    git = Checkout(**answers)
    assert checkout_commit(git, REPO) is None
    assert len(git.asked) == asked  # and it stops asking at the first thing that rules the checkout out


def test_r17_a_release_installed_from_its_wheel_pins_its_tag():
    assert release_tag(None, "0.9.0b1", "0.9.0b1") == "v0.9.0b1"
    assert release_tag("", "1.2.3", "1.2.3") == "v1.2.3"


@pytest.mark.parametrize("direct_url, installed, version", [
    (GIT_INSTALL, "0.9.0b1", "0.9.0b1"),      # a git install has a commit instead
    (None, None, "0.9.0b1"),                  # not installed at all: run from a source tree
    (None, "0.9.0b1", "0.9.0b2"),             # the install isn't the code that is running
    (None, "0.9.1.dev3", "0.9.1.dev3"),       # a development build has no tag
    (None, "0.9.0+local", "0.9.0+local"),
    (None, "v0.9.0", "v0.9.0"),               # not how a version is written
    (None, "nonsense", "nonsense"),
])
def test_r17_what_is_not_a_release_from_a_wheel_has_no_tag(direct_url, installed, version):
    assert release_tag(direct_url, installed, version) is None
