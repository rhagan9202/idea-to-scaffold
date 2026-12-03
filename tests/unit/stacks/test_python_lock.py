"""The Python skeleton's shipped lockfile (R2: every lockfile committed)."""
from __future__ import annotations

import re
from pathlib import Path
from string import Template

import pytest
from hypothesis import given
from hypothesis import strategies as st

from idea_to_scaffold.stacks import LOCK_RUNTIMES, lock_fits
from idea_to_scaffold.workspace import RUNTIMES

SKELETON = Path(__file__).resolve().parents[3] / "src/idea_to_scaffold/templates/stacks/python"
LOCK = (SKELETON / "uv.lock.tmpl").read_text(encoding="utf-8")
PYPROJECT = (SKELETON / "pyproject.toml.tmpl").read_text(encoding="utf-8")


def test_r2_the_lockfile_names_the_project_once_and_nothing_else_is_filled_in():
    assert re.findall(r"\$\{?\w+\}?", LOCK) == ["${slug}"]
    assert '[[package]]\nname = "${slug}"\nversion = "0.1.0"\nsource = { editable = "." }\n' in LOCK
    rendered = Template(LOCK).substitute(slug="streak-api")
    assert rendered.count('name = "streak-api"') == 1 and "$" not in rendered


def test_r2_the_lockfile_is_for_the_runtime_the_skeleton_is_written_for():
    assert LOCK_RUNTIMES == {"uv.lock.tmpl": "3.12"}
    assert f'requires-python = ">={LOCK_RUNTIMES["uv.lock.tmpl"]}"' in LOCK.splitlines()
    assert RUNTIMES["python"] == LOCK_RUNTIMES["uv.lock.tmpl"]  # a python component always gets the lockfile


def test_r2_the_lockfile_locks_exactly_the_dev_tools_pyproject_asks_for():
    """`uv sync --locked` refuses a lockfile whose requirements differ from pyproject.toml's."""
    asked = re.search(r'^dev = \[(.*)\]$', PYPROJECT, re.M).group(1)
    wanted = dict(re.fullmatch(r"([A-Za-z0-9_-]+)(.*)", spec).groups() for spec in re.findall(r'"([^"]+)"', asked))
    locked = dict(re.findall(r'\{ name = "([^"]+)", specifier = "([^"]+)" \}', LOCK))
    assert locked == wanted == {"pytest": ">=8", "ruff": ">=0.6"}
    assert "dependencies = []" in PYPROJECT and "[package.metadata.requires-dist]" not in LOCK
    for name in wanted:
        assert re.search(rf'\[\[package\]\]\nname = "{name}"\nversion = "\d', LOCK), name


def test_r2_every_locked_file_has_a_hash():
    files = re.findall(r"\{ url = [^}]+\}", LOCK)
    assert len(files) > 10 and all('hash = "sha256:' in entry for entry in files)


@pytest.mark.parametrize("runtime", ["3.12", " 3.12 "])
def test_r2_the_lockfile_fits_the_runtime_it_was_made_for(runtime):
    assert lock_fits("uv.lock.tmpl", runtime)


@pytest.mark.parametrize("runtime", ["3.11", "3.13", "3.1", "3.120", "312", "", "22"])
def test_r2_the_lockfile_does_not_fit_another_runtime(runtime):
    assert not lock_fits("uv.lock.tmpl", runtime)


@pytest.mark.parametrize("name", ["pyproject.toml.tmpl", "pnpm-lock.yaml", "src/uv.lock.tmpl", "uv.lock", "x/uv.lock.tmpl"])
def test_r2_a_file_that_is_not_a_runtimes_lockfile_fits_any(name):
    assert lock_fits(name, "3.11") and lock_fits(name, "22")


@given(st.text(max_size=20), st.text(max_size=6))
def test_r2_property_only_the_lockfile_can_fail_to_fit(name, runtime):
    assert lock_fits(name, runtime) or name in LOCK_RUNTIMES
