"""A repository of components, as `its scaffold` lays it out (R2).

When package.yaml declares `components`, each one gets the skeleton of its language (and framework) in its own
folder, with a lockfile of its own, and the repository's root gets what they share: the workflows, a `.gitignore`
and, for the TypeScript components, `pnpm-workspace.yaml`. The workspace keeps one lockfile per component
(`sharedWorkspaceLockfile: false`), so each skeleton's shipped lockfile is used as it is and `pnpm install
--frozen-lockfile` works in a component's folder on a fresh scaffold.

Everything here is pure: `scaffold.py` reads the templates and writes the files.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence

from .components import Component

# The runtime a component's skeleton is written for. A component has no runtime setting of its own, and
# `stack.runtime` is one language's.
RUNTIMES = {"python": "3.12", "typescript": "22"}
# What a component's own held-out folder would be, inside the component: its skeleton's test command leaves it out.
ACCEPTANCE = "tests/acceptance"
# Files of a stack's skeleton that belong to the repository, not to one program in it: the root has its own.
ROOT_ONLY = (".github/", ".gitignore")

WORKSPACE_HEAD = ("# The TypeScript components, as one pnpm workspace (written by its scaffold).\n"
                  "# Each keeps its own pnpm-lock.yaml, so `pnpm install --frozen-lockfile` runs in a component's folder.\n")


def pnpm_workspace(components: Sequence[Component]) -> str | None:
    """`pnpm-workspace.yaml` for the TypeScript components, in the order declared, or None when there is none."""
    paths = [component.path for component in components if component.language == "typescript"]
    if not paths:
        return None
    listed = "".join(f"  - {json.dumps(path)}\n" for path in paths)  # JSON's strings are YAML's
    return f"{WORKSPACE_HEAD}packages:\n{listed}sharedWorkspaceLockfile: false\n"


def component_variables(base: Mapping[str, str], component: Component) -> dict[str, str]:
    """The values a component's skeleton is filled in with: the package's (`base`), with a name, a runtime and a
    held-out folder of the component's own."""
    slug = f"{base['slug']}-{component.name}"
    runtime = RUNTIMES[component.language]
    return {**base, "slug": slug, "module": slug.replace("-", "_"), "runtime": runtime,
            "runtime_nodot": runtime.replace(".", ""), "acceptance": ACCEPTANCE}


def component_readme(base: Mapping[str, str], component: Component) -> str:
    """A component's README.md: its skeleton has none (the repository's is at the root), and the Python skeleton's
    pyproject.toml names one, so its build fails without it."""
    return f"# {base['slug']}-{component.name}\n\nThe `{component.name}` component of {base['name']}.\n"


def skeleton_files(files: Iterable[str]) -> list[str]:
    """The files of a skeleton (paths from its folder) that a component gets: all but the repository-wide ones."""
    return [rel for rel in files if not rel.startswith(ROOT_ONLY[0]) and rel != ROOT_ONLY[1]]
