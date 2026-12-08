"""The test runners whose results `its` reads, so a passing check means more than an exit code.

A check's exit code comes from the code under test (see `checks.py`). So for each runner it knows, `its` has the
runner write a JUnit XML report of its own, through an environment variable the agent's shell can't set, and reads
it back after the check:

- **pytest** (Python): `PYTEST_ADDOPTS` adds `--junitxml`, and `--ignore` for the held-out tests of items that
  aren't done. A command that names its own `--junitxml` gets that report read instead.
- **node --test** (Node's built-in runner, run directly or by an npm, pnpm or yarn script that runs it):
  `NODE_OPTIONS` adds a JUnit reporter beside the usual spec output. Node's report doesn't say which file a test is
  in, so a skip counts only when the Verify command ran it, and held-out folders aren't left out (`its land` leaves
  them out with a sparse checkout, which works for any runner). A test file that ends before its tests run
  (`process.exit(0)` in the code it imports) shows in the report as a passing test named for the file, which counts
  as an error. A test only counts as that when its name is the path of a file in the check's folder, so a test
  called "loads config.js" is still a test.

- **Vitest** (run directly, through `pnpm exec` or `npx`, or by an npm, pnpm or yarn script that runs it): Vitest
  takes its reporters from its command line and its config file, not from the environment. So `NODE_OPTIONS`
  preloads a few lines of JavaScript, written beside the report, that add a JUnit reporter (and the default one, to
  keep the usual output) to Vitest's own arguments, and `--exclude` for the held-out tests of items that aren't
  done. Arguments win over the config file, so a `reporters` setting there doesn't take the report away. Vitest
  reports a test file it couldn't load (an import that fails, no test in it, `process.exit` while it loads) as one
  failed test named for the file: that counts as an error, as pytest's collection errors do.

Any other runner (Jest, `go test`, `cargo test`) is gated on its exit code, and on the static checks of `tamper.py`,
which read test files and test settings in every language.
"""
from __future__ import annotations

import json
import re
import shlex
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

# A command that runs pytest: `pytest`, `py.test`, `uv run pytest`, `python -m pytest`, `.venv/bin/pytest`.
PYTEST_RE = re.compile(r"(?:^|[\s/\\;&|(\"'])(?:py\.test|pytest)(?:\.exe)?(?=$|[\s;&|)\"'])|-m\s+pytest\b")
# A report the command asks for itself; pytest keeps the last --junitxml it is given, so that one wins over ours.
JUNIT_OPTION_RE = re.compile(r"--junit-?xml(?:=|\s+)(\"[^\"]+\"|'[^']+'|[^\s;&|]+)")
# `node --test`, `node --import tsx --test test/`.
NODE_TEST_RE = re.compile(r"(?:^|[\s/\\;&|(\"'])node(?:\.exe)?\s+(?:[^;&|]*?\s)?--test(?=$|[\s=;&|)\"'])")
# A package-manager script: `npm test`, `npm t`, `npm run test:unit`, `pnpm test`, `yarn test`.
SCRIPT_RE = re.compile(r"(?:^|[\s;&|(])(?:npm|pnpm|yarn)(?:\.cmd)?\s+(?:run(?:-script)?\s+)?(?P<script>test(?::[\w:.-]+)?|t)"
                       r"(?=$|[\s;&|)])")
# A command that runs Vitest: `vitest run`, `pnpm exec vitest run --config x`, `npx vitest`, `node_modules/.bin/vitest`,
# `node node_modules/vitest/vitest.mjs run`.
VITEST_RE = re.compile(r"(?:^|[\s/\\;&|(\"'])vitest(?:\.cmd|\.exe|\.mjs)?(?=$|[\s;&|)\"'])")
# How node's JUnit report names a test file that ran as one test, because it ended before its own tests ran.
# `playwright test`, however it is started (pnpm exec, npx, node_modules/.bin, its cli.js); not `playwright install`
PLAYWRIGHT_RE = re.compile(r"(?:^|[\s/\\;&|(\"'])playwright(?:\.cmd|\.exe)?[\"']?\s+test(?=$|[\s;&|)\"'])"
                           r"|[/\\](?:@playwright[/\\]test|playwright)[/\\]cli\.js[\"']?\s+test(?=$|[\s;&|)\"'])")
NODE_FILE_RE = re.compile(r"\.(?:[cm]?js|[cm]?ts|jsx|tsx)$")


@dataclass(frozen=True)
class Runner:
    """A test runner `its` asks for a report. `label` is how messages name it; `early_exit` is the way code under
    test usually stops it before it reports."""

    name: str
    label: str
    early_exit: str

    def runs(self, command: str, cwd: Path) -> bool:
        raise NotImplementedError

    def prepare(self, env: dict[str, str], report: Path, ignore: list[str]) -> None:
        """Set the variables that make the runner write its report to `report` (and leave out `ignore`)."""
        raise NotImplementedError

    def report_path(self, command: str, cwd: Path, ours: Path) -> Path:
        """Where the report is: ours, unless the command asked the runner for one of its own."""
        return ours

    def cases(self, root: ET.Element) -> Iterator[tuple[str, str, ET.Element]]:
        """(test id, test file, testcase) for each test in the report; the file is "" when the report doesn't say."""
        raise NotImplementedError


class Pytest(Runner):
    def runs(self, command: str, cwd: Path) -> bool:
        return bool(PYTEST_RE.search(command))

    def prepare(self, env: dict[str, str], report: Path, ignore: list[str]) -> None:
        # pytest splits PYTEST_ADDOPTS with shlex, so the path is quoted for it and uses forward slashes on Windows
        env["PYTEST_ADDOPTS"] = " ".join([f"--junitxml={shlex.quote(report.as_posix())} -o junit_family=xunit1",
                                          *(f"--ignore={shlex.quote(p)}" for p in ignore)])

    def report_path(self, command: str, cwd: Path, ours: Path) -> Path:
        if ours.is_file():
            return ours
        named = JUNIT_OPTION_RE.findall(command)
        if named:
            path = Path(named[-1].strip("\"'"))
            return path if path.is_absolute() else cwd / path
        return ours

    def cases(self, root: ET.Element) -> Iterator[tuple[str, str, ET.Element]]:
        for case in root.iter("testcase"):  # written with junit_family=xunit1, which names the file
            name = case.get("name", "")
            file = (case.get("file") or "").replace("\\", "/")
            classname = case.get("classname", "")
            if not file:
                yield (f"{classname}::{name}" if classname else name), "", case
                continue
            module = file[:-3].replace("/", ".") if file.endswith(".py") else ""
            cls = classname[len(module) + 1:] if module and classname.startswith(module + ".") else ""
            yield "::".join(p for p in (file, cls, name) if p), file, case


def script_for(command: str, cwd: Path) -> str:
    """What the package.json in `cwd` runs for the test script `command` names (`npm test`, `pnpm test:unit`), or ""
    when it names none."""
    script = SCRIPT_RE.search(command)
    if not script:
        return ""
    return package_scripts(cwd).get("test" if script["script"] == "t" else script["script"], "")


class NodeTest(Runner):
    def runs(self, command: str, cwd: Path) -> bool:
        return bool(NODE_TEST_RE.search(command) or NODE_TEST_RE.search(script_for(command, cwd)))

    def prepare(self, env: dict[str, str], report: Path, ignore: list[str]) -> None:
        # Node splits NODE_OPTIONS on spaces outside double quotes; the spec reporter keeps the usual output
        env["NODE_OPTIONS"] = (f"--test-reporter=spec --test-reporter-destination=stdout --test-reporter=junit "
                               f"--test-reporter-destination=\"{report.as_posix()}\"")

    def cases(self, root: ET.Element) -> Iterator[tuple[str, str, ET.Element]]:
        def walk(node: ET.Element, suites: tuple[str, ...]) -> Iterator[tuple[str, str, ET.Element]]:
            for child in node:
                if child.tag == "testsuite":
                    yield from walk(child, (*suites, child.get("name", "")))
                elif child.tag == "testcase":
                    yield " > ".join((*suites, child.get("name", ""))), (child.get("file") or "").replace("\\", "/"), child
        yield from walk(root, ())


# The preload `NODE_OPTIONS` names for a Vitest run. Node loads it into every process the check starts; it acts only
# in Vitest's own (its command-line entry point), and not for the subcommands that run no tests.
# The plain `--outputFile=` form is the one a project's own `outputFile` setting can't override.
VITEST_PRELOAD = """// Written by its for one check: makes Vitest write a JUnit report beside its usual output.
const main = (process.argv[1] || "").replace(/\\\\/g, "/");
if (/\\/vitest\\/vitest\\.mjs$/.test(main) && !["list", "init", "bench"].includes(process.argv[2])) {
  process.argv.push("--reporter=default", "--reporter=junit", "--outputFile=" + {report},
                    ...{exclude}.map((path) => "--exclude=" + path));
}
"""


class Vitest(Runner):
    def runs(self, command: str, cwd: Path) -> bool:
        return bool(VITEST_RE.search(command) or VITEST_RE.search(script_for(command, cwd)))

    def prepare(self, env: dict[str, str], report: Path, ignore: list[str]) -> None:
        exclude = [glob for path in ignore for glob in (path.rstrip("/"), path.rstrip("/") + "/**")]
        preload = report.with_name("its-vitest.mjs")
        preload.write_text(VITEST_PRELOAD.replace("{report}", json.dumps(report.as_posix()))
                           .replace("{exclude}", json.dumps(exclude)), encoding="utf-8", newline="\n")
        env["NODE_OPTIONS"] = f"--import {preload.as_uri()}"  # a file URL has no spaces, and works on Windows

    def cases(self, root: ET.Element) -> Iterator[tuple[str, str, ET.Element]]:
        for case in root.iter("testcase"):
            file = (case.get("classname") or "").replace("\\", "/")
            name = case.get("name", "")
            if file and name.replace("\\", "/") == file:  # the file itself: it couldn't be loaded
                yield file, file, _as_error(case)
            else:
                yield (f"{file} > {name}" if file else name), file, case


PLAYWRIGHT_PRELOAD = """// Written by its for one check: makes Playwright write a JUnit report beside its usual output.
import { Module } from "node:module";
import { delimiter, join } from "node:path";

// The held-out tests run from a folder outside the tree (ITS_HELD_OUT), where node finds none of the runner's
// packages. A package a test imports that isn't found from there is looked for in the node_modules of the folder
// the runner was started in, as it would be for a test in that folder. Playwright's workers load this file too.
if (process.env.ITS_HELD_OUT) {
  const here = join(process.cwd(), "node_modules");
  const paths = (process.env.NODE_PATH || "").split(delimiter).filter(Boolean);
  if (!paths.includes(here)) {
    process.env.NODE_PATH = [...paths, here].join(delimiter);
    Module._initPaths();
  }
}

const main = (process.argv[1] || "").replace(/\\\\/g, "/");
if (/\\/(?:@playwright\\/test|playwright)\\/cli\\.js$/.test(main) && process.argv[2] === "test") {
  process.argv.push("--reporter=list,junit");
}
"""


class Playwright(Runner):
    """Playwright's test runner (`playwright test`): the end-to-end tests. Its JUnit report names each test by its
    file, relative to the folder the tests are in, and its title."""

    def runs(self, command: str, cwd: Path) -> bool:
        return bool(PLAYWRIGHT_RE.search(command) or PLAYWRIGHT_RE.search(script_for(command, cwd)))

    def prepare(self, env: dict[str, str], report: Path, ignore: list[str]) -> None:
        # Playwright has no option that leaves a folder out: `ignore` is for a test command that would collect the
        # held-out folder, and the end-to-end tests are told where theirs are (ITS_HELD_OUT)
        preload = report.with_name("its-playwright.mjs")
        preload.write_text(PLAYWRIGHT_PRELOAD, encoding="utf-8", newline="\n")
        env["NODE_OPTIONS"] = f"--import {preload.as_uri()}"
        env["PLAYWRIGHT_JUNIT_OUTPUT_FILE"] = str(report)

    def cases(self, root: ET.Element) -> Iterator[tuple[str, str, ET.Element]]:
        for case in root.iter("testcase"):
            file = (case.get("classname") or "").replace("\\", "/")
            name = case.get("name", "")
            yield (f"{file} > {name}" if file else name), file, case


def _as_error(case: ET.Element) -> ET.Element:
    """`case` with its failure marked as an error: the test file didn't load, so no test of it failed."""
    out = ET.Element(case.tag, case.attrib)
    for child in case:
        copy = ET.SubElement(out, "error" if child.tag == "failure" else child.tag, child.attrib)
        copy.text = child.text
    return out


PYTEST = Pytest("pytest", "pytest", "os._exit in the code under test")
NODE_TEST = NodeTest("node-test", "node --test", "process.exit in the code under test")
VITEST = Vitest("vitest", "Vitest", "the Vitest process being killed by the code under test")
PLAYWRIGHT = Playwright("playwright", "Playwright", "the Playwright process being killed by the code under test")
RUNNERS = (PYTEST, NODE_TEST, VITEST, PLAYWRIGHT)


def runner_for(command: str, cwd: Path) -> Runner | None:
    """The runner a check's command runs, if `its` can read its results."""
    return next((r for r in RUNNERS if r.runs(command, cwd)), None)


def package_scripts(cwd: Path) -> dict[str, str]:
    """The `scripts` of the package.json in `cwd`, or {}."""
    try:
        data = json.loads((cwd / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return {str(k): str(v) for k, v in scripts.items()} if isinstance(scripts, dict) else {}


def ended_early(runner: Runner, case: ET.Element, cwd: Path | None = None) -> bool:
    """Whether a testcase is node's stand-in for a test file that ended before its own tests ran: a passing test
    whose name is the file's path, relative to the folder node ran in (with `\\` on Windows) or absolute."""
    name = case.get("name", "").replace("\\", "/")
    if runner is not NODE_TEST or len(case) or not NODE_FILE_RE.search(name):
        return False
    return cwd is None or (cwd / name).is_file()  # `cwd / name` is `name` when it is absolute


# The stacks `its scaffold` has a skeleton for (templates/stacks/<name>/), the other names they go by, and the
# commands each skeleton works with as it is scaffolded: what `its new --stack` writes into package.yaml, what the
# planning prompts list, and what `its validate` suggests. `true` is a command that always passes: the node skeleton
# has no linter, so an item that adds one also sets commands.lint. {acceptance} is the held-out folder. The typescript
# skeleton's lint command type-checks first: a package has one lint command, and code that doesn't compile isn't clean.
STACK_ALIASES = {"javascript": "node", "js": "node", "nodejs": "node", "ts": "typescript"}
STACK_COMMANDS = {
    "python": {"setup": "uv sync", "test": "uv run pytest", "lint": "uv run ruff check .",
               "acceptance": "uv run pytest {acceptance}"},
    "node": {"setup": "npm install", "test": "npm test", "lint": "true",
             "acceptance": 'node --test "{acceptance}/**/*.test.js"'},
    "typescript": {"setup": "pnpm install --frozen-lockfile", "test": "pnpm test", "lint": "pnpm typecheck && pnpm lint",
                   "acceptance": "pnpm exec vitest run --config vitest.acceptance.config.ts"},
}
# The react skeleton is the typescript one with React, Vite and component tests that render into jsdom (R7): the same
# commands run it. `stack.language: typescript` with `stack.framework: react` chooses it (`skeleton`).
STACK_COMMANDS["react"] = STACK_COMMANDS["typescript"]
# The scripts the typescript and react skeletons' package.json files have for the stack's commands
# (templates/stacks/typescript/package.json.tmpl; the react one also has Vite's dev, build and preview).
TYPESCRIPT_SCRIPTS = {"test": "vitest run", "lint": "eslint .", "typecheck": "tsc --noEmit"}


# What a new scaffold runs the held-out tests with, as an oracle (`gate.acceptance_run: oracle`): from a folder
# outside the tree (`{held_out}`), in an environment that isn't the project's, so they can't import its code, and the
# command that runs the program (`commands.entry`), which they drive. {module} is the Python package's name.
ORACLE_COMMANDS = {
    "python": {"acceptance": "uv run --no-project --with pytest pytest -q {held_out}",
               "entry": "uv run python -m {module}"},
    "node": {"acceptance": 'node --test "{held_out}/**/*.test.js"', "entry": "node ."},
}


def oracle_commands(language: object, module: str) -> dict[str, str]:
    """The oracle's commands for the stack's skeleton, or {} for a stack with no skeleton."""
    return {k: v.replace("{module}", module) for k, v in ORACLE_COMMANDS.get(stack_name(language), {}).items()}


def stack_name(language: object) -> str:
    """The skeleton folder for a `stack.language`: `javascript` is `node`."""
    name = str(language or "").strip().lower()
    return STACK_ALIASES.get(name, name)


def skeleton(language: object, framework: object = "") -> str:
    """The skeleton folder for a stack: the language's own, or `react` for TypeScript with the React framework."""
    name = stack_name(language)
    if name == "typescript" and str(framework or "").strip().lower() == "react":
        return "react"
    return name


# A skeleton's lockfile that holds only for one runtime (the file's name in the skeleton: the runtime it was locked
# for). uv's lockfile records `requires-python`, and uv refuses it when pyproject.toml asks for another.
LOCK_RUNTIMES = {"uv.lock.tmpl": "3.12"}


def lock_fits(name: str, runtime: str) -> bool:
    """Whether the skeleton file `name` can be written for `runtime`: any file but a lockfile made for another."""
    return name not in LOCK_RUNTIMES or LOCK_RUNTIMES[name] == runtime.strip()


def stack_commands(language: object, acceptance: str = "tests/acceptance") -> dict[str, str]:
    """The commands the stack's skeleton works with, or {} for a stack with no skeleton."""
    commands = STACK_COMMANDS.get(stack_name(language), {})
    folder = str(acceptance).strip().strip("/")
    return {k: v.replace("{acceptance}", folder) for k, v in commands.items()}


def node_test_files(acceptance: str) -> str:
    """The test files the node stack's `npm test` runs, as quoted globs for package.json: every `*.test.js` under
    tests/ except the held-out folder. `node --test` alone would run the held-out tests too, so a held-out test
    written before its item lands would fail on the integration branch and in CI, and show the agent what it checks.
    `its land` runs the held-out tests itself, with `commands.acceptance`."""
    parent, _, name = str(acceptance).strip().strip("/").rpartition("/")
    if parent == "tests" and name and not any(c in name for c in '*?[]{}()!"\\'):
        return f'\\"tests/*.test.js\\" \\"tests/!({name})/**/*.test.js\\"'
    return '\\"tests/**/*.test.js\\"'


def skeleton_scripts(language: object, acceptance: str = "tests/acceptance") -> dict[str, str] | None:
    """The scripts the stack's skeleton puts in package.json (the node skeleton's only one is `test`), or None for a
    stack whose skeleton has no package.json."""
    if stack_name(language) in ("typescript", "react"):
        return dict(TYPESCRIPT_SCRIPTS)
    if stack_name(language) != "node":
        return None
    return {"test": "node --test " + node_test_files(acceptance).replace('\\"', '"')}
