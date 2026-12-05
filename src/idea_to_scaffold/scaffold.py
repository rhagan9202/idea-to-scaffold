"""Create a project repository from a planning package."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from string import Template

import yaml

from . import blocks, containers, gitx, pin, workspace
from .backlog import BacklogError, load_backlog
from .components import Component
from .gate import DEFAULT_ACCEPTANCE, DEFAULT_MODES
from .linker import link_package
from .package import GENERATED_MARKER, Package, parse_front_matter, templates_dir
from .stacks import LOCK_RUNTIMES, lock_fits, node_test_files, oracle_commands, skeleton, stack_name
from .upgrade import DISTRIBUTION, ITS_REPO, installed_direct_url  # ITS_REPO: where scaffolded CI installs `its` from
from .validate import Report, validate

SCAFFOLD_WARN = {"dependency_added": "enforce it once the lockfile is committed, or the first setup trips it"}
# The Node skeleton has no lint script: the first items write one, which is honest work this check would refuse.
NODE_LINT_WARN = "enforce it once package.json has its lint script"


def gate_block(pkg: Package) -> str:
    """The `gate:` section a new scaffold appends to package.yaml: every check enforced, except the ones in
    SCAFFOLD_WARN, `lint_config_changed` on the Node stack, and `no_touches` while an open item still has no Touches
    (validate would fail CI on them)."""
    warn = dict(SCAFFOLD_WARN)
    if stack_name(pkg.language) == "node":
        warn["lint_config_changed"] = NODE_LINT_WARN
    try:
        bare = [i.id for i in load_backlog(pkg) if i.status in ("todo", "in-progress", "blocked") and not i.touches]
    except BacklogError:
        bare = []
    if bare:
        listed = ", ".join(bare[:4]) + (", ..." if len(bare) > 4 else "")
        warn["no_touches"] = f"enforce it once every open item has Touches ({listed} has none yet)"
    return (
        "\n# The done gate. A new scaffold enforces every check, including the ones that start in warn mode for older\n"
        "# projects. Set one to warn (reported, never refusing) if it misfires on honest work here.\n"
        "gate:\n  checks:\n" + "".join(f"    {kind}: warn  # {warn[kind]}\n" if kind in warn
                                       else f"    {kind}: enforce\n" for kind in sorted(DEFAULT_MODES))
        + "  # The test-strength check: land and gate try small wrong versions of the lines a branch changed, and note\n"
        "  # (never refuse) the ones the item's Verify doesn't catch. off turns it off; mutation_timeout caps it.\n"
        "  mutation: warn\n  mutation_timeout: 120\n"
        "  # The seconds one gate run may take in all (containers, setup, every check). At the limit the run is stopped\n"
        "  # and fails with a check named time_limit that says where the time went. timeout is one check's limit.\n"
        "  time_limit: 900\n"
    )


SERVICES_BLOCK = (
    "  # The containers the gate starts before its checks and removes after (compose.yaml): every run gets a database\n"
    "  # of its own, empty, and a check reaches it at DB_HOST and DB_PORT. Docker has to be running for done, land and\n"
    "  # gate. Once the api has migrations, name the command that runs them: it runs first, on the empty database.\n"
    "  # The browser is the one the end-to-end tests drive (BROWSER_HOST and BROWSER_PORT; e2e/playwright.config.ts).\n"
    "  # Only the held-out tests use it (acceptance), so its done, which never runs them, doesn't start or build it.\n"
    "  services:\n    compose: compose.yaml\n    start: [db, browser]\n    acceptance: [browser]\n"
    "    # migrate: {command: \"uv run alembic upgrade head\", folder: apps/api}\n"
)

E2E_BLOCK = (
    "  # The held-out tests are end-to-end tests (commands.acceptance runs Playwright from e2e/): they are copied to a\n"
    "  # folder outside the tree and run from there (ITS_HELD_OUT names it), so nothing a branch adds sits beside them.\n"
    "  acceptance_run: black-box\n"
)

WEB_PORT = 5173  # where the scaffolded web app answers for the end-to-end tests; e2e/playwright.config.ts names it too
APP_NOTE = (
    "  # The app the gate starts for the held-out tests, and stops afterwards (gate.app): each program in its folder,\n"
    "  # in the check's sandbox, waited for at `ready`. The browser's container loads its pages through the tests\n"
    "  # (e2e/playwright.config.ts), so the app needs no port open to anything else. Add the api once it serves HTTP.\n"
)
API_LINE = '{command: "uv run python -m app", folder: %s, ready: "http://127.0.0.1:8000/health"}'


def app_block(components: Sequence[Component]) -> str:
    """`gate.app` for a scaffold with components: the first React component, served by Vite at WEB_PORT, with the
    line for a Python component's API as a comment (its skeleton serves nothing yet). All of it is a comment when no
    component is a React app."""
    web = next((c for c in components if c.framework == "react"), None)
    api = next((c for c in components if c.language == "python"), None)
    api_line = f"    # api: {API_LINE % (api.path if api else 'apps/api')}\n"
    if web is None:
        return APP_NOTE + "  # app:\n" + api_line
    return (APP_NOTE + "  app:\n" + api_line
            + f'    web: {{command: "pnpm exec vite --host 127.0.0.1 --port {WEB_PORT} --strictPort", folder: {web.path}, '
              f'ready: "http://127.0.0.1:{WEB_PORT}/"}}\n')


ORACLE_BLOCK = (
    "  # The held-out tests run as an oracle: from a folder outside the tree, in an environment of their own, driving\n"
    "  # the program through commands.entry (its_oracle.run) and never importing its code, so nothing in a branch\n"
    "  # runs inside the test process to rewrite their results. in-tree or black-box import the code instead.\n"
    "  acceptance_run: oracle\n"
)


def _oracle_commands(text: str, oracle: dict[str, str]) -> str:
    """package.yaml's commands for the oracle: `acceptance` set to the oracle's when it is unset or the stack's own,
    and `entry` added when it isn't there."""
    found = re.search(r"(?m)^commands:[ \t]*(?:#.*)?\n", text)
    if not found:
        return text
    head, sep, rest = text[:found.start()], text[found.start():found.end()], text[found.end():]
    body, end, tail = rest.partition("\n\n")
    lines = body.split("\n")
    blank = 0
    while lines and not lines[-1].strip():  # appended lines go before the block's trailing blank lines
        lines.pop()
        blank += 1
    command = oracle["acceptance"]
    quoted = f"'{command}'" if '"' in command else f'"{command}"'
    for i, line in enumerate(lines):
        if re.match(r"^  acceptance:\s*", line) and ("{held_out}" not in line):
            lines[i] = f"  acceptance: {quoted}   # the held-out tests, as an oracle (gate.acceptance_run)"
    if not any(re.match(r"^  acceptance:", ln) for ln in lines):
        lines.append(f"  acceptance: {quoted}   # the held-out tests, as an oracle (gate.acceptance_run)")
    if not any(re.match(r"^  entry:", ln) for ln in lines):
        lines.append(f'  entry: "{oracle["entry"]}"   # runs the program: the oracle\'s held-out tests drive it')
    return head + sep + "\n".join(lines + [""] * blank) + end + tail


def _has_entry(text: str) -> bool:
    """Whether package.yaml's text sets `commands.entry`, as YAML reads it."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return False
    commands = data.get("commands") if isinstance(data, dict) else None
    return isinstance(commands, dict) and bool(str(commands.get("entry") or "").strip())


ITS_SOURCE = f"git+{ITS_REPO}"


def _its_commit() -> str | None:
    """The commit of the `its` running now, when it can be known: from the record of a git install, or from the
    git checkout an editable install runs from (only when that checkout is clean and its origin is ITS_REPO)."""
    here = Path(__file__).resolve().parent

    def git(*args: str) -> str | None:
        try:
            proc = gitx.run(here, *args, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        return proc.stdout.strip() if proc.returncode == 0 else None

    return pin.installed_commit(installed_direct_url()) or pin.checkout_commit(git, ITS_REPO)


def _its_release() -> str | None:
    """The release tag (`v0.9.0b1`) of the `its` running now, when it was installed from a release's wheel or sdist
    (a package index, or a file from the GitHub release)."""
    from importlib import metadata

    from . import __version__
    try:
        installed = metadata.version(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        installed = None
    return pin.release_tag(installed_direct_url(), installed, __version__)


def its_source(pkg: Package, warnings: list[str] | None = None) -> str:
    """What scaffolded CI installs `its` from: `its_source` in package.yaml, else ITS_SOURCE pinned to the commit
    of the `its` doing the scaffolding, or to its release tag, so CI keeps checking with the same rules until
    someone moves the pin."""
    configured = pkg.get("its_source")
    if configured:
        return str(configured)
    commit = _its_commit() or _its_release()
    if commit:
        return f"{ITS_SOURCE}@{commit}"
    if warnings is not None:
        warnings.append("CI installs its unpinned, from the latest commit: set its_source in package.yaml to "
                        f"{ITS_SOURCE}@<tag or commit> to pin it")
    return ITS_SOURCE


class ScaffoldError(Exception):
    pass


@dataclass
class Result:
    path: Path
    files: list[str] = field(default_factory=list)
    report: Report | None = None
    committed: bool = False
    remote: str | None = None
    warnings: list[str] = field(default_factory=list)


def _marker(source: str) -> str:
    return GENERATED_MARKER.format(source=source)


def _variables(pkg: Package, warnings: list[str] | None = None) -> dict[str, str]:
    runtime = str(pkg.get("stack.runtime", "3.12"))
    cmds = pkg.commands
    return {
        "name": pkg.name,
        "slug": pkg.slug,
        "summary": pkg.summary,
        "module": pkg.slug.replace("-", "_"),
        "runtime": runtime,
        "runtime_nodot": runtime.replace(".", ""),
        "cmd_setup": cmds.get("setup", "true"),
        "cmd_test": cmds.get("test", "true"),
        "cmd_lint": cmds.get("lint", "true"),
        "cmd_run": cmds.get("run", ""),
        "its_source": its_source(pkg, warnings),
        "node_tests": node_test_files(pkg.get("gate.acceptance_path") or DEFAULT_ACCEPTANCE),
        "acceptance": str(pkg.get("gate.acceptance_path") or DEFAULT_ACCEPTANCE).strip().strip("/"),
    }


def _write(root: Path, rel: str, content: str, written: list[str]) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8", newline="\n")
    written.append(rel)


def _copy_tree(src: Path, dest_root: Path, dest_prefix: str, written: list[str]) -> None:
    for path in sorted(src.rglob("*")):
        if path.is_file() and path.suffix != ".orig" and path.name != "backlog.json":  # the mirror is generated
            rel = f"{dest_prefix}/{path.relative_to(src).as_posix()}"
            target = dest_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            written.append(rel)


def available_stacks() -> list[str]:
    stacks = templates_dir() / "stacks"
    return sorted(p.name for p in stacks.iterdir() if p.is_dir())


def _render_tree(source: Path, files: list[str], prefix: str, variables: dict[str, str], root: Path,
                 written: list[str], warnings: list[str], pin_warnings: list[str]) -> None:
    """Write a skeleton's `files` (paths from `source`) under `prefix` in `root`, filled in with `variables`."""
    for name in files:
        rel = name.replace("__module__", variables["module"])
        if rel.endswith(".tmpl"):
            rel = rel[: -len(".tmpl")]
        if not lock_fits(name, variables["runtime"]):
            warnings.append(f"the skeleton's {rel} is for Python {LOCK_RUNTIMES[name]} and stack.runtime is "
                            f"{variables['runtime'].strip()}, so no lockfile was written: run uv lock and commit {rel}")
            continue
        text = (source / name).read_text(encoding="utf-8")
        if "${its_source}" in text:
            warnings.extend(w for w in pin_warnings if w not in warnings)  # only when CI installs its
        _write(root, prefix + rel, Template(text).safe_substitute(variables), written)


def _files(folder: Path) -> list[str]:
    return [path.relative_to(folder).as_posix() for path in sorted(folder.rglob("*")) if path.is_file()]


def _render_stack(pkg: Package, root: Path, written: list[str], warnings: list[str]) -> None:
    stacks = templates_dir() / "stacks"
    pin_warnings: list[str] = []
    variables = _variables(pkg, pin_warnings)
    components = pkg.components.items
    if components:
        _render_components(components, variables, root, written, warnings, pin_warnings)
        return
    stack = stacks / skeleton(pkg.language, pkg.get("stack.framework"))
    if not stack.is_dir():
        warnings.append(
            f"no skeleton for stack.language {pkg.language!r} (available: {', '.join(available_stacks())}); "
            "used the generic skeleton (empty src/ and tests/, no build or CI files)"
        )
        stack = stacks / "generic"
    _render_tree(stack, _files(stack), "", variables, root, written, warnings, pin_warnings)


def _render_components(components: list[Component], variables: dict[str, str], root: Path, written: list[str],
                       warnings: list[str], pin_warnings: list[str]) -> None:
    """A repository of components (`workspace.py`): the root gets what they share, and each component the skeleton
    of its language and framework in its own folder, lockfile included."""
    shared = templates_dir() / "workspace"
    _render_tree(shared, _files(shared), "", {**variables, **containers.variables(),
                                             "node_runtime": workspace.RUNTIMES["typescript"],
                                             "python_runtime": workspace.RUNTIMES["python"]},
                 root, written, warnings, pin_warnings)
    listing = workspace.pnpm_workspace(components)
    if listing is not None:
        _write(root, "pnpm-workspace.yaml", listing, written)
    for component in components:
        stack = templates_dir() / "stacks" / skeleton(component.language, component.framework)
        _render_tree(stack, workspace.skeleton_files(_files(stack)), component.path + "/",
                     workspace.component_variables(variables, component), root, written, warnings, pin_warnings)
        _write(root, f"{component.path}/README.md", workspace.component_readme(variables, component), written)


def _protect(root: Path) -> list[str]:
    """Make its-gate.yml's jobs required checks on the new repository (`its protect`); warnings when GitHub won't."""
    from .contract import WorkError
    from .protect import protect
    try:
        protect(Package.load(root))
    except (WorkError, OSError, ValueError) as exc:
        return [f"its-gate.yml's jobs aren't required checks yet, so a pull request can merge without them: {exc}. "
                "Run its protect once that is fixed"]
    return []


def _fill_agents_md(pkg: Package, text: str) -> str:
    """Replace the template's angle-bracket placeholders with manifest values, leaving real content alone."""
    cmds = pkg.commands
    replacements = {
        "<Project Name>": pkg.name,
        "<language>": str(pkg.get("stack.language", "")),
        "<runtime>": str(pkg.get("stack.runtime", "")),
        "<framework>": str(pkg.get("stack.framework", "") or "none"),
        "<setup>": cmds.get("setup", ""),
        "<test>": cmds.get("test", ""),
        "<lint>": cmds.get("lint", ""),
        "<run>": cmds.get("run", ""),
    }
    for key, value in replacements.items():
        text = text.replace(key, value)
    return text


def _adapters(pkg: Package, root: Path, written: list[str]) -> None:
    agents = set(pkg.agents)
    if "claude" in agents:
        _write(root, "CLAUDE.md", f"{_marker('AGENTS.md')}\n@AGENTS.md\n", written)
        for playbook in pkg.playbooks():
            fm, _ = parse_front_matter(playbook.read_text(encoding="utf-8"))
            name = str(fm.get("id") or playbook.stem)
            description = str(fm.get("description") or fm.get("title") or name).replace("\n", " ")
            body = (
                "---\n"
                f"name: {name}\n"
                f"description: {json.dumps(description, ensure_ascii=False)}\n"
                "---\n"
                f"{_marker(f'docs/playbooks/{playbook.name}')}\n"
                f"Follow the procedure in `docs/playbooks/{playbook.name}`, and the rules in `AGENTS.md`.\n"
            )
            _write(root, f".claude/skills/{name}/SKILL.md", body, written)
    if "copilot" in agents:
        _write(
            root,
            ".github/copilot-instructions.md",
            f"{_marker('AGENTS.md')}\n"
            "Follow the instructions in [AGENTS.md](../AGENTS.md) at the repository root.\n"
            "Planning docs in `docs/planning/` are the source of truth; procedures are in `docs/playbooks/`.\n",
            written,
        )
    if "cursor" in agents:
        _write(
            root,
            ".cursor/rules/00-project.mdc",
            "---\ndescription: Project-wide rules\nalwaysApply: true\n---\n"
            f"{_marker('AGENTS.md')}\n"
            "Follow @AGENTS.md. Planning docs in `docs/planning/` are the source of truth; "
            "procedures are in `docs/playbooks/`.\n",
            written,
        )
    # Codex reads AGENTS.md natively; nothing to generate.


def _handoff(pkg: Package, report: Report) -> str:
    """The first-session brief. It names no item's status: `its next` answers that live, so this file never goes
    stale as the backlog moves."""
    first = str(pkg.get("first_task") or "").strip()
    cmd_lines = blocks.md_block(blocks.command_lines(pkg))
    open_items = "\n".join(f"- {w}" for w in report.warnings) or "- None."
    if first:
        pick = f"Start with {first}, as the plan asks."
        prompt = f"Read HANDOFF.md and AGENTS.md, then follow docs/playbooks/implement-task.md for {first}."
    else:
        pick = "Work the backlog in order:"
        prompt = (
            "Read HANDOFF.md and AGENTS.md, run its next to pick the next ready backlog item, "
            "then follow docs/playbooks/implement-task.md for it."
        )
    return f"""# Handoff: {pkg.name}

{pkg.summary}

This repository was scaffolded from an approved planning package. Everything an
agent needs is in the repo; there is no other context.

## Read first
1. `AGENTS.md`: rules for every agent
2. `docs/planning/README.md`: the planning index. It links every doc and says where each ID is defined
3. `docs/planning/07-backlog.md`: the only list of work items
4. `docs/playbooks/`: repeatable procedures

## Commands
{cmd_lines}

## Start here
{pick}

- `its next` prints the next ready item: the first `todo` whose dependencies are `done` (`--json` for agents).
- `its start <ID>` marks it `in-progress`; `its done <ID>` runs its checks and marks it `done`.
- Without `its`, read `docs/planning/07-backlog.md` and apply the same rule by hand.

## Running several agents (the lead)
AGENTS.md has what an agent needs to work one item. Running the work is the lead's, from `main` in the main checkout:

- `its start <ID> --worktree` gives an item its own branch and worktree, and the branch is the claim. Items run side
  by side only when their **Touches** say they change different files; `its next --parallel` lists the ones that
  can start now.
- `its status` shows every claim's state, and `its claims` which claim branches would conflict before anyone merges.
- `its brief <ID>` writes the task for a vendor's agent (`--github` puts it on an issue), and `its adopt <branch> <ID>`
  takes its branch in. Keep held-out tests in the store (`its heldout add <ID>`), which a clone doesn't fetch.
- `its land` merges finished branches one at a time, runs the checks and the held-out tests on each merged result,
  and undoes a merge that fails (`--push --release` also pushes `main` and removes the landed claims).
- `its promote <ID>` (or `its renumber`) gives proposed `T-new-...` items their permanent IDs.

## Kick-off prompt
Use the same prompt with any agent:

> {prompt}

- **Codex CLI:** `codex "{prompt}"`
- **Claude Code:** `claude "{prompt}"` (playbooks are also available as skills)
- **Copilot:** open an issue with the prompt above and assign it to Copilot, or paste it into Copilot Chat in agent mode
- **Cursor:** paste the prompt into the Agent panel

## Open items when this repo was scaffolded
{open_items}
"""


def _readme(pkg: Package) -> str:
    return f"""# {pkg.name}

{pkg.summary}

- Plan and requirements: [`docs/planning/`](docs/planning/)
- Agent instructions: [`AGENTS.md`](AGENTS.md)
- Getting started for agents: [`HANDOFF.md`](HANDOFF.md)
- Running several agents, briefing vendors' agents and landing their work: [`HANDOFF.md`](HANDOFF.md#running-several-agents-the-lead)
"""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return gitx.run(root, *args)


def _git_commit(root: Path, message: str) -> None:
    if _git(root, "init", "-b", "main").returncode != 0:
        # Older git without -b
        _git(root, "init")
        _git(root, "checkout", "-b", "main")
    _git(root, "add", "-A")
    identity: list[str] = []
    if not _git(root, "config", "user.email").stdout.strip():
        identity = ["-c", "user.name=idea-to-scaffold", "-c", "user.email=idea-to-scaffold@localhost"]
    result = gitx.run(root, *identity, "commit", "-m", message)
    if result.returncode != 0:
        raise ScaffoldError(f"git commit failed: {result.stderr.strip() or result.stdout.strip()}")


def scaffold(
    package_dir: Path,
    out_dir: Path,
    *,
    force: bool = False,
    git: bool = True,
    github: str | None = None,
    allow_unready: bool = False,
    hooks: bool = False,
) -> Result:
    pkg = Package.load(Path(package_dir))
    report = validate(pkg)
    if not report.valid:
        raise ScaffoldError("package is not valid:\n  " + "\n  ".join(report.errors))
    if not report.ready and not allow_unready:
        names = ", ".join(rel.split("/")[-1] for rel in pkg.ready_requires_approved)
        raise ScaffoldError(
            f"package is valid but not ready ({names} must be approved). "
            "Use --allow-unready to scaffold anyway.\n  " + "\n  ".join(report.warnings)
        )

    root = Path(out_dir) / pkg.slug
    src_root = pkg.root.resolve()
    target = root.resolve()
    if target == src_root or src_root.is_relative_to(target) or target.is_relative_to(src_root):
        raise ScaffoldError(
            f"the target {root} overlaps the package being scaffolded ({pkg.root}); choose a different --out"
        )
    if root.exists() and any(root.iterdir()):
        if not force:
            raise ScaffoldError(f"{root} already exists and is not empty (use --force to replace it)")
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)

    result = Result(path=root, report=report)
    written = result.files

    _render_stack(pkg, root, written, result.warnings)
    _copy_tree(pkg.planning_dir, root, "docs/planning", written)
    if "docs/planning/package.yaml" not in written:
        shutil.copy2(pkg.manifest_path, root / "docs/planning/package.yaml")
        written.append("docs/planning/package.yaml")
    if "gate" not in pkg.manifest:
        block = gate_block(pkg)
        if "    no_touches: warn" in block:
            result.warnings.append("some open items have no Touches, so the gate holds them to no scope: "
                                   "gate.checks.no_touches is left at warn; give each a Touches line, then set it to "
                                   "enforce")
        manifest = root / "docs/planning/package.yaml"
        text = manifest.read_text(encoding="utf-8")
        if pkg.components.items:  # the scaffold wrote them a compose.yaml (`_render_components`)
            block += E2E_BLOCK + SERVICES_BLOCK + app_block(pkg.components.items)
        # A repository of components has no one program for an oracle's held-out tests to drive.
        oracle = {} if pkg.components.items else oracle_commands(pkg.get("stack.language"), pkg.slug.replace("-", "_"))
        if oracle:
            changed = _oracle_commands(text, oracle)
            if _has_entry(changed):
                text = changed
                block += ORACLE_BLOCK
            else:  # oracle mode with no program to start would fail every held-out test: stay in-tree
                result.warnings.append("package.yaml's commands block isn't laid out as its expects, so the held-out "
                                       "tests run in-tree: set commands.entry and gate.acceptance_run: oracle to run "
                                       "them as an oracle")
        manifest.write_text(text + ("" if text.endswith("\n") else "\n") + block, encoding="utf-8",
                            newline="\n")
    if pkg.playbooks_dir.is_dir():
        _copy_tree(pkg.playbooks_dir, root, "docs/playbooks", written)
    agents_md = pkg.path_of("AGENTS.md").read_text(encoding="utf-8")
    _write(root, "AGENTS.md", _fill_agents_md(pkg, agents_md), written)
    _adapters(pkg, root, written)
    repo_pkg = Package.load(root)
    link_package(repo_pkg, adopt=True, commands=True)  # cross-link docs in their repo locations, write the index
    if "docs/planning/README.md" not in written:
        written.append("docs/planning/README.md")
    _write(root, "HANDOFF.md", _handoff(repo_pkg, report), written)
    if not (root / "README.md").exists():
        _write(root, "README.md", _readme(pkg), written)
    if hooks:
        from .hooks import hook_agents, install_hooks
        written += install_hooks(root, hook_agents(pkg))["written"]

    if git:
        _git_commit(
            root,
            f"chore: scaffold {pkg.slug} from planning package\n\n"
            "Generated by idea-to-scaffold. Planning docs in docs/planning/ are the source of truth.",
        )
        result.committed = True
        if github is not None:
            repo = github or pkg.slug
            proc = subprocess.run(
                ["gh", "repo", "create", repo, "--private", "--source", ".", "--remote", "origin", "--push"],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if proc.returncode != 0:
                raise ScaffoldError(
                    "scaffold and commit succeeded, but creating the GitHub repo failed: "
                    + (proc.stderr.strip() or proc.stdout.strip())
                )
            result.remote = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else repo
            if (root / ".github/workflows/its-gate.yml").is_file():
                result.warnings.extend(_protect(root))
    return result
