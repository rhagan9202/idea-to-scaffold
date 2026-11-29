"""Whether a package's commands and items fit the stack they run on: the warnings `its validate` gives for setups
that read well in the plan and fail once the checks run. Each comes from a round 5 incident that was the tool's
fault, not the plan's:

- **A folder given to `node --test`.** Node takes its arguments as files or globs, so `node --test tests/acceptance/`
  fails ("Could not find", or "Cannot find module") whatever the folder holds, and `its land` blamed the item. A quoted
  glob works: `node --test "tests/acceptance/**/*.test.js"`. An unquoted `**` is expanded by the shell, and sh matches
  it as `*`, one folder deep.
- **A test command that also runs the held-out tests.** A held-out test written before its item lands then fails on
  the integration branch and in CI, and its failure shows the agent what it checks.
- **A script the package doesn't have.** `npm run lint` when package.json has no `lint` script fails every check and
  CI. The node skeleton's package.json has only `test`, so in a planning package an item has to add the script
  (with package.json in its Touches).
- **No `commands.acceptance`.** `its land` and `its gate` then never run the held-out tests.
- **A Verify that isn't one command in backticks**, which `its done` doesn't run (`its propose --verify` wrote one
  without backticks).
- **A Touches path that git ignores** (the node skeleton's `*.log` hid a `.log` fixture), so the item's commits leave
  it out and land's clean checkout doesn't have it.

None of them is an error: a plan can be right in ways this can't see. Each message says what works instead.
"""
from __future__ import annotations

import posixpath
import re
from fnmatch import fnmatchcase
from pathlib import Path

from . import gitx
from .backlog import BacklogError, BacklogItem, load_backlog
from .gate import DEFAULT_ACCEPTANCE
from .package import Package
from .stacks import PYTEST_RE, package_scripts, skeleton_scripts, stack_commands, stack_name
from .touches import covered

# A shell word (quotes kept, so a quoted glob can be told from one the shell expands) or a command separator.
TOKEN_RE = re.compile(r"""(?P<sep>&&|\|\||[;|&])|(?P<word>(?:"[^"]*"|'[^']*'|[^\s;&|"'])+)""")
GLOB_CHARS = "*?[{"
# node options that take the next word as their value (`--import tsx`); `--opt=value` needs no entry
NODE_VALUE_OPTIONS = {"--import", "--require", "-r", "--loader", "--experimental-loader", "--test-reporter",
                      "--test-reporter-destination", "--test-name-pattern", "--test-skip-pattern",
                      "--test-concurrency", "--test-timeout", "--test-shard", "--env-file", "--conditions", "-C",
                      "--input-type", "--test-coverage-include", "--test-coverage-exclude", "--watch-path",
                      "--test-isolation", "--experimental-test-module-mocks"}
PYTEST_VALUE_OPTIONS = {"-k", "-m", "-c", "-p", "-o", "-n", "--rootdir", "--ignore", "--ignore-glob", "--deselect",
                        "--junitxml", "--junit-xml", "--maxfail", "--tb", "--cov", "--cov-report", "--basetemp",
                        "--confcutdir", "--log-level", "--durations", "--dist", "-W", "--import-mode", "--override-ini"}
MANAGERS = ("npm", "pnpm", "yarn")
TEST_ALIASES = {"test", "t", "tst"}  # npm's names for `npm test`
RUN_ALIASES = {"run", "run-script", "rum", "urn"}
# Words a Verify value starts with when it is a command that only lacks its backticks.
RUNNER_WORDS = {"node", "npm", "npx", "pnpm", "yarn", "bun", "deno", "uv", "uvx", "python", "python3", "py", "pytest",
                "py.test", "go", "cargo", "make", "sh", "bash", "ruff", "tox", "nox", "poetry", "pipenv", "mvn",
                "gradle", "./gradlew", "dotnet", "ctest", "just", "rake", "bundle", "rspec", "php", "composer",
                "jest", "vitest", "mocha", "hatch", "pdm"}
STATUSES = ("todo", "in-progress", "blocked", "proposed")  # items whose Verify and Touches still matter


def _words(segment: list[str]) -> list[str]:
    return [re.sub(r"""["']""", "", w) for w in segment]


def segments(command: str) -> list[list[str]]:
    """The command's simple commands, each as its words with their quotes kept."""
    out: list[list[str]] = [[]]
    for m in TOKEN_RE.finditer(command):
        if m.group("sep"):
            out.append([])
        else:
            out[-1].append(m.group("word"))
    return [s for s in out if s]


def _base(word: str) -> str:
    name = posixpath.basename(re.sub(r"""["']""", "", word).replace("\\", "/")).lower()
    for suffix in (".exe", ".cmd"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name


def _positionals(words: list[str], takes_value: set[str]) -> list[str]:
    out, skip = [], False
    for word in words:
        if skip:
            skip = False
            continue
        bare = re.sub(r"""["']""", "", word)
        if bare.startswith("-"):
            skip = bare in takes_value
            continue
        out.append(word)
    return out


def node_test_args(segment: list[str]) -> list[str] | None:
    """The file arguments (quotes kept) of a `node --test` simple command, or None when it doesn't run it."""
    for i, word in enumerate(segment):
        if _base(word) == "node":
            rest = segment[i + 1:]
            if "--test" not in _words(rest):
                return None
            return _positionals(rest, NODE_VALUE_OPTIONS)
    return None


def pytest_args(segment: list[str]) -> list[str] | None:
    """The path arguments of a simple command that runs pytest, or None when it doesn't."""
    text = " ".join(segment)
    if not PYTEST_RE.search(text):
        return None
    words = _words(segment)
    for i, word in enumerate(words):
        if _base(word) in ("pytest", "py.test") or (word == "-m" and i + 1 < len(words) and words[i + 1] == "pytest"):
            start = i + (2 if word == "-m" else 1)
            return [w for w in _positionals(segment[start:], PYTEST_VALUE_OPTIONS)]
    return []


def script_calls(segment: list[str]) -> list[str] | None:
    """The package.json scripts a simple command runs (`npm test` is `test`, `npm run lint` is `lint`), or None
    when it runs a package manager somewhere this can't follow (`--prefix`, another folder)."""
    words = _words(segment)
    if not words or _base(words[0]) not in MANAGERS:
        return []
    rest = words[1:]
    if any(w in ("--prefix", "-C", "--dir", "--cwd", "--workspace", "-w", "--filter") or
           w.startswith(("--prefix=", "--dir=", "--cwd=", "--workspace=", "--filter=")) for w in rest):
        return None
    args = [w for w in rest if not w.startswith("-")]
    if not args:
        return []
    if args[0] in TEST_ALIASES:
        return ["test"]
    if args[0] in RUN_ALIASES and len(args) > 1:
        return [args[1]]
    return []


def _norm(path: str) -> str:
    path = re.sub(r"""["']""", "", path).replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def reaches(arg: str, folder: str) -> bool:
    """Whether a test runner given `arg` (a file, a folder or a glob) would run files in `folder`."""
    arg, folder = _norm(arg), folder.strip("/")
    if arg in ("", ".", "./"):
        return True
    if "!(" in arg:
        return False  # an extglob that leaves a folder out, as the node skeleton's test script does
    cut = min((arg.index(c) for c in GLOB_CHARS if c in arg), default=None)
    if cut is None:
        bare = arg.rstrip("/")
        return bare == folder or bare.startswith(folder + "/") or folder.startswith(bare + "/")
    prefix = arg[:cut].rpartition("/")[0]
    prefix = prefix + "/" if prefix else ""
    if prefix.startswith(folder + "/"):
        return True
    if not (folder + "/").startswith(prefix):
        return False
    rest = arg[len(prefix):]
    first, _, more = rest.partition("/")
    nxt = folder[len(prefix):].split("/")[0]
    return first == "**" or ("**" in more and fnmatchcase(nxt, first)) or (
        bool(more) and fnmatchcase(nxt, first) and folder[len(prefix):].count("/") == 0)


def _ignored_by_config(root: Path, folder: str) -> bool:
    """Whether pytest's own settings (pyproject.toml, pytest.ini, setup.cfg, tox.ini) leave `folder` out."""
    pattern = re.compile(r"--ignore(?:-glob)?[=\s]+[\"']?(?:\./)?" + re.escape(folder.strip("/")) + r"/?[\"'\s,\]]")
    for name in ("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini"):
        try:
            text = (root / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if pattern.search(text + " "):
            return True
    return False


class Context:
    """What the commands run against: the repository's package.json and pytest settings, or, in a planning package,
    the skeleton `its scaffold` will write for the stack."""

    def __init__(self, pkg: Package) -> None:
        self.pkg = pkg
        policy = pkg.get("gate.acceptance_path") or DEFAULT_ACCEPTANCE
        self.folder = str(policy).strip().strip("/")
        self.repo = pkg.repo_layout
        self.stack = stack_name(pkg.language)
        if self.repo:
            has_json = (pkg.root / "package.json").is_file()
            self.scripts: dict[str, str] | None = package_scripts(pkg.root) if has_json else None
            self.pytest_ignores = _ignored_by_config(pkg.root, self.folder)
        else:
            self.scripts = skeleton_scripts(self.stack, self.folder)
            self.pytest_ignores = self.stack == "python"  # the python skeleton's addopts leaves the folder out

    @property
    def where(self) -> str:
        return "package.json" if self.repo else f"the {self.stack} skeleton's package.json"

    def expand(self, command: str, depth: int = 0) -> list[list[str]]:
        """The simple commands `command` runs, with each package.json script it calls replaced by the script."""
        out: list[list[str]] = []
        for segment in segments(command):
            called = script_calls(segment)
            if called and self.scripts is not None and depth < 3 and all(c in self.scripts for c in called):
                for name in called:
                    out += self.expand(self.scripts[name], depth + 1)
            else:
                out.append(segment)
        return out


def _folder_args(args: list[str], pkg: Package, repo: bool) -> list[str]:
    """The `node --test` arguments that name a folder: a trailing slash, an existing folder, or a path with no glob
    and no file extension."""
    out = []
    for word in args:
        bare = _norm(word)
        if any(c in bare for c in GLOB_CHARS):
            continue
        name = posixpath.basename(bare.rstrip("/"))
        if bare.endswith("/") or (repo and (pkg.root / bare).is_dir()) or (bare and "." not in name):
            out.append(bare)
    return out


def node_warnings(label: str, command: str, ctx: Context) -> list[str]:
    out = []
    for segment in ctx.expand(command):
        args = node_test_args(segment)
        if args is None:
            continue
        for folder in _folder_args(args, ctx.pkg, ctx.repo):
            out.append(f"{label} runs `node --test {folder}`, but node --test takes files or globs, not a folder, so it "
                       f"fails whatever {folder} holds; give it a quoted glob: "
                       f"node --test \"{folder.rstrip('/')}/**/*.test.js\"")
        for word in args:
            if "**" in word and not word.startswith(("'", '"')):
                out.append(f"{label} gives node --test {word} unquoted, so the shell expands it, and sh matches ** as *: "
                           f"one folder deep. Quote it (\"{_norm(word)}\") so node expands it")
    return out


def collects(command: str, ctx: Context) -> bool:
    """Whether `command` would run the tests in the held-out folder."""
    for segment in ctx.expand(command):
        args = node_test_args(segment)
        if args is not None and (not args or any(reaches(a, ctx.folder) for a in args)):
            return True  # with no files, node runs every *.test.js it finds, the held-out ones too
        args = pytest_args(segment)
        if args is not None:
            text = " ".join(_words(segment))
            if ctx.pytest_ignores or re.search(r"--ignore(?:-glob)?[=\s]+(?:\./)?" + re.escape(ctx.folder), text):
                continue
            if not args or any(reaches(a, ctx.folder) for a in args):
                return True
    return False


def script_warnings(label: str, command: str, ctx: Context, adds_scripts: bool = False) -> list[str]:
    """Scripts `command` runs that package.json doesn't define. In a planning package, `adds_scripts` (an open item
    has package.json in its Touches) means an item can add them, as the plan's first item usually does."""
    out = []
    has_cd = any(_base(seg[0]) in ("cd", "pushd") for seg in segments(command))
    for segment in segments(command):
        called = script_calls(segment)
        if not called or has_cd or (adds_scripts and not ctx.repo):
            continue
        if ctx.scripts is None:
            if ctx.repo:
                out.append(f"{label} runs `{' '.join(_words(segment))}`, but there is no package.json at the "
                           "repository root")
            continue
        for name in called:
            if name in ctx.scripts:
                continue
            fix = (f"so it fails: add a {name} script to package.json, or change {label}" if ctx.repo else
                   f"and no open item has package.json in its Touches to add one, so it fails in every check and in "
                   f"CI. Set {label} to \"true\", or give an item the job (with package.json in its Touches)")
            defined = ", ".join(sorted(ctx.scripts)) or "none"
            out.append(f"{label} runs `{' '.join(_words(segment))}`, but {ctx.where} has no {name} script (its "
                       f"scripts: {defined}), {fix}")
    return out


def verify_warning(item: BacklogItem) -> str | None:
    """Why an item's Verify isn't run by `its done` though it looks like a command, or None."""
    value = item.verify.strip()
    if not value or value.lower().startswith("manual") or item.verify_command is not None:
        return None
    if "`" not in value:
        first = value.split()[0]
        if _base(first) in RUNNER_WORDS or first in RUNNER_WORDS:
            return (f"{item.id}: Verify {value!r} isn't in backticks, so its done doesn't run it; write it as "
                    f"`{value}`")
        return None
    return (f"{item.id}: Verify has a command in backticks and other words too, so its done doesn't run it; make the "
            "whole value the one backticked command, and put the rest in Done when")


def ignored_touches(pkg: Package, items: list[BacklogItem]) -> list[str]:
    """Touches that git ignores, in a scaffolded repository: the item's commits would leave them out."""
    paths = sorted({p for i in items for p in i.touches if p and not p.startswith("!")})
    if not pkg.repo_layout or not paths:
        return []
    top = gitx.out(pkg.root, "rev-parse", "--show-toplevel", check=False).strip()
    if not top:
        return []
    proc = gitx.run(pkg.root, "check-ignore", "-v", "-z", "--stdin",
                    input=b"".join(p.encode() + b"\0" for p in paths), binary=True)
    fields = proc.stdout.decode("utf-8", "replace").split("\0") if proc.returncode in (0, 1) else []
    found: dict[str, str] = {}
    for i in range(0, len(fields) - 3, 4):
        source, line, pattern, path = fields[i:i + 4]
        if source and not pattern.startswith("!"):
            found[path] = f"{posixpath.basename(source.replace(chr(92), '/'))}:{line}: {pattern}"
    out = []
    for item in items:
        for path in item.touches:
            if path in found:
                out.append(f"{item.id}: Touches {path} is ignored by git ({found[path]}), so the item's commits leave "
                           f"it out and its land's clean checkout doesn't have it; un-ignore it in .gitignore "
                           f"(!{path}) or rename it")
    return out


def warnings(pkg: Package) -> list[str]:
    """The fit warnings for the package's commands and its open items."""
    ctx = Context(pkg)
    commands = pkg.commands
    try:
        items = [i for i in load_backlog(pkg) if i.status in STATUSES]
    except BacklogError:
        items = []
    adds_scripts = any(covered("package.json", i.touches) for i in items if i.status != "proposed")
    out: list[str] = []
    for name in ("setup", "test", "lint", "run", "acceptance"):
        command = commands.get(name, "").strip()
        if not command or command == "true":
            continue
        label = f"commands.{name}"
        out += node_warnings(label, command, ctx)
        out += script_warnings(label, command, ctx, adds_scripts)
    test = commands.get("test", "").strip()
    if test and test != "true" and collects(test, ctx):
        fix = ("leave the folder out: the node skeleton's test script runs "
               f"node --test \"tests/*.test.js\" \"tests/!({posixpath.basename(ctx.folder)})/**/*.test.js\""
               if ctx.stack == "node" else
               f"leave the folder out (pytest: --ignore={ctx.folder} in addopts, as the python skeleton does)")
        out.append(f"commands.test (`{test}`) runs the held-out tests in {ctx.folder}/ too, so a held-out test written "
                   f"before its item lands fails on the integration branch and in CI, and shows the agent what it "
                   f"checks; {fix}")
    if not commands.get("acceptance", "").strip():
        default = stack_commands(ctx.stack, ctx.folder).get("acceptance")
        out.append(f"commands.acceptance isn't set, so its land and its gate never run the held-out tests in "
                   f"{ctx.folder}/" + (f"; for this stack: acceptance: '{default}'" if default else ""))
    for item in items:
        verify = item.verify_command
        if verify:
            out += node_warnings(f"{item.id}'s Verify", verify, ctx)
        problem = verify_warning(item)
        if problem:
            out.append(problem)
    out += ignored_touches(pkg, [i for i in items if i.status != "proposed"])
    return out
