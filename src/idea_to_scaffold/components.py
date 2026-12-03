"""Components: the parts of a repository that are built and checked on their own.

`package.yaml` can declare them, for a repository that holds more than one program (a web front end and an API):

    components:
      web:
        path: apps/web
        language: typescript
        commands: {setup: "pnpm install --frozen-lockfile", test: "pnpm test", lint: "pnpm lint"}
      api:
        path: apps/api
        language: python
        commands: {test: "uv run pytest"}

A component is a name, a folder inside the repository, a language and its own commands, and it can name its
`framework` (`react` chooses the React skeleton when `its scaffold` writes a typescript component). No two components share a
folder, and none sits inside another, so every file belongs to at most one. A package without `components` is one
program, checked with the top-level `commands`, as before.

`parse_components` is pure: it takes what YAML read and returns the components that are well formed beside a
problem for each one that isn't. It never raises, whatever was written.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

LANGUAGES = ("python", "typescript")
COMMANDS = ("setup", "test", "lint", "typecheck", "acceptance")
SETTINGS = ("path", "language", "framework", "commands")

_NAME = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", re.ASCII)
_ABSOLUTE = re.compile(r"/|~|[A-Za-z]:")
_PATTERN = re.compile(r"[*?\[\]]")
_BETWEEN_NAMES = re.compile(r"[,`\s]+")
NO_NAME = ("—", "-", "–", "none", "n/a")  # what a backlog field holds when it is left empty on purpose
CLOSED = ("done", "dropped")  # item statuses that are history: validate leaves their components alone


@dataclass(frozen=True)
class Component:
    name: str
    path: str                 # folders from the repository root, joined with `/`: `apps/web`
    language: str             # one of LANGUAGES
    commands: dict[str, str]  # the commands that are set, in the order of COMMANDS; `test` always is
    framework: str = ""       # optional, lowercase: `react` chooses the React skeleton for a typescript component

    @property
    def folders(self) -> tuple[str, ...]:
        """The path's folders, in the form two paths are compared in: Windows and macOS ignore case."""
        return tuple(part.casefold() for part in self.path.split("/"))


@dataclass
class Components:
    """What `components` in package.yaml holds: the well-formed ones, in the order written, and what is wrong
    with the rest."""
    items: list[Component] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)  # every name written as text, well formed or not

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.items]

    def get(self, name: str) -> Component | None:
        return next((c for c in self.items if c.name == name), None)


def _kind(value: object) -> str:
    return type(value).__name__


def clean_path(written: object) -> tuple[str, str]:
    """A component's path as (folders joined with `/`, "") or as ("", why it can't be used)."""
    if written is None or (isinstance(written, str) and not written.strip()):
        return "", "is required"
    if not isinstance(written, str):
        return "", f"must be text, not {_kind(written)}"
    text = written.strip()
    if "\\" in text:
        return "", f"{written!r} must use / between folders"
    if _ABSOLUTE.match(text):
        return "", f"{written!r} must be relative to the repository root"
    if "\n" in text or "\r" in text:
        return "", f"{written!r} must be one line"
    if _PATTERN.search(text):
        return "", f"{written!r} must be one folder, not a pattern"
    parts = [part.strip() for part in text.split("/") if part.strip() not in ("", ".")]
    if not parts:
        return "", f"{written!r} can't be the repository root: a component is a folder inside it"
    if _ABSOLUTE.match(parts[0]):  # `./~` and `./C:` are `~` and `C:` once the `./` is dropped
        return "", f"{written!r} must be relative to the repository root"
    if ".." in parts:
        return "", f"{written!r} can't leave the repository (..)"
    if parts[0].casefold() == ".git":
        return "", f"{written!r} can't be inside .git"
    return "/".join(parts), ""


def _language(written: object) -> tuple[str, str]:
    if written is None or written == "":
        return "", "is required: python or typescript"
    language = written.strip().lower() if isinstance(written, str) else ""
    if language not in LANGUAGES:
        return "", f"{written!r} must be python or typescript"
    return language, ""


_FRAMEWORK = re.compile(r"[a-z0-9][a-z0-9._+-]{0,39}", re.ASCII)


def _framework(written: object) -> tuple[str, str]:
    """A component's framework as (its name in lowercase, "") or as ("", why it can't be used). It is optional."""
    if written is None:
        return "", ""
    if not isinstance(written, str):
        return "", f"must be text, not {_kind(written)}"
    name = written.strip().lower()
    if name and not _FRAMEWORK.fullmatch(name):
        return "", f"{written!r} must be one name (react, fastapi)"
    return name, ""


def _commands(written: object, where: str) -> tuple[dict[str, str], list[str]]:
    if written is None or written == {}:
        return {}, [f"{where} is required, with at least test"]
    if not isinstance(written, dict):
        return {}, [f"{where} must be a mapping ({', '.join(COMMANDS)}), not {_kind(written)}"]
    problems = [f"{where}.{key} isn't a command ({', '.join(COMMANDS)})" for key in written if key not in COMMANDS]
    found: dict[str, str] = {}
    for name in COMMANDS:
        value = written.get(name)
        if value is None:
            continue
        if not isinstance(value, str):
            problems.append(f"{where}.{name} must be text, not {_kind(value)}")
        elif value.strip():
            found[name] = value.strip()
    if "test" not in found and not any(p.startswith(f"{where}.test ") for p in problems):
        problems.append(f"{where}.test is required")
    return found, problems


def _overlap(new: Component, others: list[Component]) -> str:
    """Why `new` can't have its folder beside `others`, or "" when it can."""
    mine = new.folders
    for other in others:
        theirs = other.folders
        if mine == theirs:
            return f"{new.path} is the folder of components.{other.name} too"
        if mine[:len(theirs)] == theirs:
            return f"{new.path} is inside components.{other.name} ({other.path})"
        if theirs[:len(mine)] == mine:
            return f"{new.path} holds components.{other.name} ({other.path})"
    return ""  # mutation: ok, the caller only reads whether it is empty, and mypy holds it to text


def parse_components(raw: object) -> Components:
    """The components `raw` declares. `raw` is the value of `components` in package.yaml as YAML read it (None
    when the key is absent)."""
    found = Components()
    if raw is None or raw == {}:
        return found
    if not isinstance(raw, dict):
        found.problems.append(f"components must be a mapping of name: {{path, language, commands}}, not {_kind(raw)}")
        return found
    for name, entry in raw.items():
        if isinstance(name, str):
            found.written.append(name)
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            found.problems.append(f"components: the name {name!r} must be lowercase letters, digits and hyphens, "
                                  "starting with a letter (web, api, admin-ui)")
            continue
        where = f"components.{name}"
        if not isinstance(entry, dict):
            found.problems.append(f"{where} must be a mapping with path, language and commands, not {_kind(entry)}")
            continue
        problems = [f"{where}: {key} isn't a component setting ({', '.join(SETTINGS)})"
                    for key in entry if key not in SETTINGS]
        path, why = clean_path(entry.get("path"))
        if why:
            problems.append(f"{where}.path {why}")
        language, why = _language(entry.get("language"))
        if why:
            problems.append(f"{where}.language {why}")
        framework, why = _framework(entry.get("framework"))
        if why:
            problems.append(f"{where}.framework {why}")
        commands, more = _commands(entry.get("commands"), f"{where}.commands")
        problems += more
        if not problems:
            component = Component(name, path, language, commands, framework)
            why = _overlap(component, found.items)
            if why:
                problems.append(f"{where}.path {why}")
            else:
                found.items.append(component)
        found.problems += problems
    return found


def parse_names(value: str) -> list[str]:
    """The component names in a backlog item's `Components` field (`web, api`), each once, in the order written.
    Commas, spaces and backticks separate names; a dash or `none` is no name."""
    names: list[str] = []
    for name in _BETWEEN_NAMES.split(value):
        if name and name.lower() not in NO_NAME and name not in names:
            names.append(name)
    return names


def item_problems(named: list[str], status: str, components: Components) -> list[str]:
    """What is wrong with the components a backlog item names, given its status and what package.yaml declares.
    An open item names at least one; a name must be one package.yaml declares. A `done` or `dropped` item is
    history and is left alone, and a `proposed` one need not name any yet."""
    if status in CLOSED:
        return []
    known = components.written
    if not known:
        if named and not components.problems:
            return [f"Components names {', '.join(named)}, but package.yaml declares no components"]
        return []
    if not named:
        return [] if status == "proposed" else [
            f"has no Components: name the components it belongs to ({', '.join(known)})"]
    return [f"Components names {name}, which package.yaml doesn't declare (the components are {', '.join(known)})"
            for name in named if name not in known]


# --- which components a change touches ---------------------------------------------------------------------------

def component_of(path: str, components: Sequence[Component]) -> Component | None:
    """The component whose folder holds `path` (a path from the package root, as git gives it), or None for a
    path outside every component. Folders are compared without case, as components are when they are declared, so
    `Apps/Web/x.ts` counts for `apps/web` on every system. A path with `..` in it is never guessed at."""
    parts = tuple(part.casefold() for part in path.split("/") if part not in ("", "."))
    if ".." in parts:
        return None
    for component in components:
        folders = component.folders
        if parts[:len(folders)] == folders:
            return component
    return None


@dataclass(frozen=True)
class Touched:
    """Changed paths, sorted by the component they belong to."""
    by_component: dict[str, list[str]]  # name -> its changed paths; only components with one, in declared order
    outside: list[str]                  # the changed paths no component holds, in the order given

    @property
    def names(self) -> list[str]:
        return list(self.by_component)


def touched(paths: Iterable[str], components: Sequence[Component]) -> Touched:
    """Sort changed `paths` into the components they touch. Each path counts once and is kept as it was given."""
    groups: dict[str, list[str]] = {component.name: [] for component in components}
    outside: list[str] = []
    for path in dict.fromkeys(paths):
        component = component_of(path, components)
        (groups[component.name] if component is not None else outside).append(path)
    return Touched({name: group for name, group in groups.items() if group}, outside)


class _Change(Protocol):
    @property
    def path(self) -> str: ...
    @property
    def old_path(self) -> str | None: ...


def changed_paths(changes: Iterable[_Change]) -> list[str]:
    """Every path a list of changes names: where each file is now and, for one that moved, where it was. A file
    moved out of a component changes that component too."""
    paths: list[str] = []
    for change in changes:
        paths.append(change.path)
        if change.old_path:
            paths.append(change.old_path)
    return paths


# --- which components' checks a change runs ----------------------------------------------------------------------

DOC_FOLDER = "docs"
DOC_SUFFIX = ".md"
CHECKS = ("test", "lint", "typecheck")  # what the gate runs for a component; setup and acceptance are asked for


def is_doc(path: str) -> bool:
    """Whether `path` is documentation: anything in the top-level `docs` folder, or a Markdown file anywhere.
    A change to documentation outside the components runs no component's checks."""
    parts = [part.casefold() for part in path.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return False
    return parts[0] == DOC_FOLDER or parts[-1].endswith(DOC_SUFFIX)


@dataclass(frozen=True)
class Selection:
    """The components whose checks a change runs."""
    components: list[Component]  # in declared order
    reasons: dict[str, str]      # name -> why it runs, for the report
    everything: str | None       # the changed file outside the components that made every one run, if one did
    declared: tuple[str, ...] = ()  # every component's name, run or not

    @property
    def names(self) -> list[str]:
        return [component.name for component in self.components]

    def to_dict(self) -> dict[str, object]:
        """For a report: which components there are, which ran, why, and the outside file behind `everything`."""
        return {"declared": list(self.declared), "ran": self.names, "reasons": dict(self.reasons),
                "everything": self.everything}


def select(changed: Touched, components: Sequence[Component]) -> Selection:
    """Which components' checks run for a change: the ones it touches, and no others. But a changed file outside
    every component that isn't documentation (a root lockfile, a workspace file, CI) can break any of them, so it
    runs them all."""
    if not components:
        return Selection([], {}, None)
    declared = tuple(component.name for component in components)
    shared = next((path for path in changed.outside if not is_doc(path)), None)
    if shared is not None:
        return Selection(list(components), {c.name: f"{shared} is outside every component" for c in components},
                         shared, declared)
    chosen = [c for c in components if c.name in changed.by_component]
    reasons = {}
    for component in chosen:
        first, *rest = changed.by_component[component.name]
        reasons[component.name] = f"{first} and {len(rest)} more changed" if rest else f"{first} changed"
    return Selection(chosen, reasons, None, declared)


@dataclass(frozen=True)
class ComponentCheck:
    component: str
    path: str     # the component's folder: where the command runs
    name: str     # one of COMMANDS
    command: str

    @property
    def label(self) -> str:
        return f"{self.component}:{self.name}"


def named(names: Iterable[str], components: Sequence[Component]) -> Selection:
    """The components an item names, in declared order: what its brief can say will run before a file has changed.
    A name that isn't declared is left out (`item_problems` reports it)."""
    wanted = set(names)
    chosen = [component for component in components if component.name in wanted]
    return Selection(chosen, {component.name: "the item names it" for component in chosen}, None,
                     tuple(component.name for component in components))


def component_checks(selection: Selection, *names: str) -> list[ComponentCheck]:
    """The commands to run for a selection, component by component: `names` in the order given (test, lint and
    typecheck when none is), leaving out a command a component doesn't set or sets to `true`."""
    return [ComponentCheck(component.name, component.path, name, component.commands[name])
            for component in selection.components for name in (names or CHECKS)
            if component.commands.get(name, "").strip() not in ("", "true")]


def selection_for(changes: Iterable[_Change], components: Sequence[Component]) -> Selection:
    """The components whose checks run for a branch's `changes` (the gate's list of them)."""
    return select(touched(changed_paths(changes), components), components)


# --- which test command runs which test files --------------------------------------------------------------------

@dataclass(frozen=True)
class Suite:
    """A test command and the changed test files it is the one to run."""
    label: str              # `test` for the top-level command, `web:test` for a component's
    command: str
    folder: str             # where it runs: the component's folder, or "" for the package root
    setup: str              # the component's setup command, "" when it has none or for the root
    files: tuple[str, ...]


def _runs(command: str) -> bool:
    return command.strip() not in ("", "true")


def suites(files: Iterable[str], components: Sequence[Component], root_test: str = "") -> tuple[list[Suite], list[str]]:
    """Sort changed test `files` by the command that runs them: a component's `test` for the files in its folder,
    the top-level `root_test` for the rest. Returns the suites (the root's first, then in declared order) and the
    files no command runs: a component's whose `test` is `true`, or the rest when there is no top-level command."""
    changed = touched(files, components)
    found: list[Suite] = []
    left: list[str] = []
    if changed.outside and _runs(root_test):
        found.append(Suite("test", root_test.strip(), "", "", tuple(changed.outside)))
    else:
        left += changed.outside
    for component in components:
        mine = changed.by_component.get(component.name)
        if not mine:
            continue
        if _runs(component.commands["test"]):
            setup = component.commands.get("setup", "")
            found.append(Suite(f"{component.name}:test", component.commands["test"].strip(), component.path,
                               setup.strip() if _runs(setup) else "", tuple(mine)))
        else:
            left += mine
    return found, left
