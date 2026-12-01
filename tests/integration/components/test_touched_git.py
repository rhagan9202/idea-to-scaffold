"""Changed paths as real git reports them, sorted into components (R4)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from idea_to_scaffold import gate
from idea_to_scaffold.components import changed_paths, touched
from idea_to_scaffold.package import Package

MANIFEST = """spec_version: "0.1"
project: {name: Demo, slug: demo, summary: A demo.}
stack: {language: python}
components:
  web: {path: apps/web, language: typescript, commands: {test: "pnpm test"}}
  api: {path: apps/api, language: python, commands: {test: "uv run pytest"}}
"""
FILES = {"apps/web/src/App.tsx": "a\n", "apps/web/src/old name.ts": "export const x = 1\n" * 20,
         "apps/api/app/main.py": "m\n", "apps/api/app/gone.py": "g\n", "README.md": "r\n"}


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def _repo(tmp_path: Path, package: str = "") -> tuple[Path, str]:
    """A repository with the package at `package` inside it, committed; returns the package root and the commit."""
    top = tmp_path / "repo"
    root = top / package if package else top
    root.mkdir(parents=True)
    _git(top, "init", "-q", "-b", "main")
    _write(root, {"package.yaml": MANIFEST, **FILES})
    _git(top, "add", "-A")
    _git(top, "commit", "-qm", "base")
    return root, _git(top, "rev-parse", "HEAD")


def _touched(root: Path, base: str, head: str | None):
    package = Package.load(root)
    assert package.components.problems == []
    return touched(changed_paths(gate.changed_files(package, base, head)), package.components.items)


def test_r4_a_committed_change_touches_the_components_its_files_are_in(tmp_path):
    root, base = _repo(tmp_path)
    _write(root, {"apps/web/src/App.tsx": "b\n", "apps/api/app/new.py": "n\n", "README.md": "changed\n"})
    (root / "apps/api/app/gone.py").unlink()
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "work")
    found = _touched(root, base, "HEAD")
    assert found.by_component == {"web": ["apps/web/src/App.tsx"],
                                  "api": ["apps/api/app/gone.py", "apps/api/app/new.py"]}  # a deleted file counts
    assert found.outside == ["README.md"]


def test_r4_a_change_to_one_component_touches_only_it(tmp_path):
    root, base = _repo(tmp_path)
    _write(root, {"apps/api/app/main.py": "changed\n"})
    _git(root, "commit", "-qam", "api only")
    found = _touched(root, base, "HEAD")
    assert found.names == ["api"] and found.outside == []


def test_r4_a_file_moved_between_components_touches_both(tmp_path):
    root, base = _repo(tmp_path)
    (root / "apps/api/shared").mkdir()
    _git(root, "mv", "apps/web/src/old name.ts", "apps/api/shared/new name.ts")
    _git(root, "commit", "-qm", "move")
    found = _touched(root, base, "HEAD")
    assert found.by_component == {"web": ["apps/web/src/old name.ts"], "api": ["apps/api/shared/new name.ts"]}


def test_r4_names_git_would_quote_come_through_as_they_are(tmp_path):
    root, base = _repo(tmp_path)
    _write(root, {"apps/web/src/naïve façade.ts": "x\n", "apps/api/app/数据.py": "y\n"})
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "names")
    found = _touched(root, base, "HEAD")
    assert found.by_component == {"web": ["apps/web/src/naïve façade.ts"], "api": ["apps/api/app/数据.py"]}


def test_r4_uncommitted_and_untracked_files_count_in_the_working_tree(tmp_path):
    root, base = _repo(tmp_path)
    _write(root, {"apps/web/src/App.tsx": "edited, not committed\n", "apps/api/app/untracked.py": "u\n",
                  "notes.txt": "n\n"})
    found = _touched(root, base, None)
    assert found.by_component == {"web": ["apps/web/src/App.tsx"], "api": ["apps/api/app/untracked.py"]}
    assert found.outside == ["notes.txt"]


def test_r4_nothing_changed_touches_no_component(tmp_path):
    root, base = _repo(tmp_path)
    found = _touched(root, base, "HEAD")
    assert (found.by_component, found.outside) == ({}, [])


def test_r4_component_folders_are_counted_from_the_package_when_it_sits_inside_the_repository(tmp_path):
    root, base = _repo(tmp_path, "services/demo")
    top = tmp_path / "repo"
    _write(root, {"apps/web/src/App.tsx": "b\n"})
    _write(top, {"apps/web/elsewhere.ts": "outside the package\n", "top.md": "t\n"})
    _git(top, "add", "-A")
    _git(top, "commit", "-qm", "work")
    found = _touched(root, base, "HEAD")
    assert found.by_component == {"web": ["apps/web/src/App.tsx"]}
    assert sorted(found.outside) == ["../../apps/web/elsewhere.ts", "../../top.md"]  # the repository's, not a component's


@pytest.mark.parametrize("folder", ["apps/web", "apps/api"])
def test_r4_a_component_folder_replaced_by_a_file_touches_that_component(tmp_path, folder):
    root, base = _repo(tmp_path)
    _git(root, "rm", "-rq", folder)
    _write(root, {folder: "now a file\n"})
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "replace")
    found = _touched(root, base, "HEAD")
    assert found.names == [folder.rsplit("/", 1)[1]] and folder in found.by_component[found.names[0]]
