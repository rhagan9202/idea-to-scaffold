"""`its scaffold` ships the Python skeleton's lockfile, at the root and in a python component, and real uv accepts
it as it is (R2: every lockfile committed)."""
from __future__ import annotations

from pathlib import Path

from idea_to_scaffold.scaffold import scaffold

from .real import real_tools
from .real import run as _run
from .test_fullstack_scaffold import API, WEB, _components

NO_LOCK = "the skeleton's uv.lock is for Python 3.12"


def _runtime(plan: Path, runtime: str) -> Path:
    manifest = plan / "package.yaml"
    text = manifest.read_text()
    assert 'runtime: "3.12"' in text
    manifest.write_text(text.replace('runtime: "3.12"', f'runtime: "{runtime}"'))
    return plan


def test_r2_a_python_scaffold_has_its_lockfile_named_for_the_project(plan, tmp_path):
    result = scaffold(plan, tmp_path / "out", git=False)
    lock = (result.path / "uv.lock").read_text()
    assert lock.count('name = "streak"') == 1 and "$" not in lock and 'requires-python = ">=3.12"' in lock
    assert "uv.lock" in result.files and not (result.path / "uv.lock.tmpl").exists()
    assert not [w for w in result.warnings if "uv.lock" in w]


def test_r2_a_python_component_has_its_lockfile_named_for_the_component(plan, tmp_path):
    result = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False)
    lock = (result.path / "apps/api/uv.lock").read_text()
    assert lock.count('name = "streak-api"') == 1 and "$" not in lock
    assert not (result.path / "uv.lock").exists() and not (result.path / "apps/web/uv.lock").exists()


def test_r2_a_python_component_is_locked_for_its_own_runtime_whatever_the_packages_is(plan, tmp_path):
    result = scaffold(_components(_runtime(plan, "3.11"), API, names="api"), tmp_path / "out", git=False)
    assert (result.path / "apps/api/uv.lock").is_file() and not [w for w in result.warnings if "uv.lock" in w]


def test_r2_a_scaffold_for_another_python_gets_no_lockfile_and_says_what_to_do(plan, tmp_path):
    result = scaffold(_runtime(plan, "3.11"), tmp_path / "out", git=False)
    assert not (result.path / "uv.lock").exists() and "uv.lock" not in result.files
    found = [w for w in result.warnings if "uv.lock" in w]
    assert found == [f"{NO_LOCK} and stack.runtime is 3.11, so no lockfile was written: run uv lock and commit uv.lock"]
    assert 'requires-python = ">=3.11"' in (result.path / "pyproject.toml").read_text()


def test_r2_each_component_has_a_readme_its_build_can_read(plan, tmp_path):
    result = scaffold(_components(plan, WEB, API), tmp_path / "out", git=False)
    assert (result.path / "apps/api/README.md").read_text() == "# streak-api\n\nThe `api` component of Streak.\n"
    assert (result.path / "apps/web/README.md").read_text() == "# streak-web\n\nThe `web` component of Streak.\n"
    assert "apps/api/README.md" in result.files and 'readme = "README.md"' in (
        result.path / "apps/api/pyproject.toml").read_text()


# --- with real uv --------------------------------------------------------------------------------------------------

def _uv_passes(root: Path) -> None:
    before = (root / "uv.lock").read_bytes()
    for command in (("uv", "lock", "--check"), ("uv", "sync", "--locked"), ("uv", "run", "--locked", "pytest", "-q"),
                    ("uv", "run", "--locked", "ruff", "check", ".")):
        done = _run(root, *command)
        assert done.returncode == 0, (command, done.stdout + done.stderr)
    assert (root / "uv.lock").read_bytes() == before  # uv took the shipped lockfile as it is


@real_tools
def test_r2_real_uv_takes_a_python_scaffolds_lockfile_as_it_is(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=True).path
    _uv_passes(root)
    assert _run(root, "git", "status", "--porcelain", "--untracked-files=all").stdout == ""


@real_tools
def test_r2_real_uv_takes_a_python_components_lockfile_as_it_is(plan, tmp_path):
    root = scaffold(_components(plan, WEB, API), tmp_path / "out", git=True).path
    _uv_passes(root / "apps/api")
    assert _run(root, "git", "status", "--porcelain", "--untracked-files=all").stdout == ""


@real_tools
def test_r2_real_uv_refuses_the_lockfile_once_pyproject_asks_for_something_else(plan, tmp_path):
    root = scaffold(plan, tmp_path / "out", git=False).path
    pyproject = root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("dependencies = []", 'dependencies = ["tomli>=2"]'))
    assert _run(root, "uv", "lock", "--check").returncode != 0
