"""The done gate's checks, one pipeline for `its done`, `its land` and `its gate`.

Each of the three used to assemble the same steps on its own, and they drifted: land skipped red on parent for a
claim branch (G4), and `its gate` ran the branch's tip, not the merge land would test (G6). Now each builds the tree
to check and calls `run_checks`, which runs the same steps in the same order:

1. the plan: the item's Verify (always the integration branch's), then the test and lint commands, then the
   held-out tests where they run (`acceptance`, land and gate only);
2. in a throwaway worktree, the held-out view: the folders of items that aren't done are left out (or, for `its
   done`, the whole acceptance folder, as in an agent's own worktree), then `commands.setup`;
3. the checks;
4. what the test reports say about the checks that passed (`checks.result_findings`);
5. red on parent: do the branch's new and changed tests fail on the code it forked from?

The trees differ, and that is the point of each command: `its done` checks the agent's checkout (in place, or with
`--clean` a throwaway worktree of what a commit would hold), `its land` the merge into the integration branch, and
`its gate` the same merge, built the same way. The findings that come from the diff (`gate.inspect`) are refused
before any of this, by `refusal`.

This module also holds the git plumbing the three share: a snapshot of a checkout as a commit, a throwaway worktree,
and the merge land and gate test.
"""
from __future__ import annotations

import contextlib
import dataclasses
import re
import secrets
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from . import claims as cl
from . import gate, gitx, heldout, judge, mutation, relay, services, tamper
from .apps import Program
from .backlog import BacklogItem, load_backlog
from .budget import CHECK as CHECK_TIME_LIMIT
from .budget import Budget
from .checks import RESULT_KINDS, Check, Settings, checks_for, result_findings
from .components import ComponentCheck, Selection, component_checks, selection_for, suites
from .gating import changed_tests, red_on_parent
from .ids import META_FILES
from .linker import link_package
from .mirror import BACKLOG_JSON
from .package import Package
from .touches import covered
from .view import shown

IDENTITY = gitx.IDENTITY  # for commits only `its` reads
# Ignored files that are never the work: caches and installed packages, by folder, and compiled Python.
CACHE_DIRS = frozenset({"__pycache__", "node_modules", "venv", "env", "site-packages", "dist-packages", "htmlcov",
                        "coverage", "dist", "build", "target"})
CACHE_SUFFIXES = (".pyc", ".pyo", ".egg-info", ".tsbuildinfo")


def verdict(reason: str | None, message: str, *, findings: list[dict] | None = None, checks: list[dict] | None = None,
            **more) -> dict:
    """What the pipeline says: `passed` with no `reason`, else why not (`check_failed`, or a gate refusal's code)."""
    return {"passed": reason is None, "reason": reason, "message": message, "findings": findings or [],
            "checks": checks or [], **more}


def refusal(inspection: gate.Inspection) -> dict | None:
    """The refusal for the diff's own findings (test changes first, since they matter most), or None."""
    blocking = inspection.blocking()
    if not blocking:
        return None
    tests = [f for f in blocking if f["kind"] in gate.TEST_KINDS]
    return verdict(gate.refusal(blocking), (tests or blocking)[0]["message"], findings=blocking)


def run_checks(pkg: Package, ident: str, inspection: gate.Inspection, item: BacklogItem, here: Path, *,
               tree: Path | None = None, acceptance: bool = False, done: set[str] | None = None,
               ignore: list[str] | tuple[str, ...] = (), keep_going: bool = False, red: bool = True,
               strength: bool = False, on_check: Callable[[Check], None] | None = None,
               then: Callable[[judge.CheckRunner], dict] | None = None,
               only: tuple[str, ...] | None = None) -> dict:
    """Run the item's checks in `here` (the package folder of the tree being checked) and judge them.

    `tree` is the throwaway worktree `here` is in, if any: setup runs there, and the held-out folders are set up
    for it. `acceptance` adds the held-out tests, of the items in `done` (land and gate); without it the whole
    acceptance folder is left out of `tree`, as `its start --worktree` leaves it out of an agent's. `ignore` is for
    a check run in place (`its done` on a checkout that has the folder): the held-out folders pytest skips.
    `keep_going` runs every check after one fails (`its done`, so the agent sees all of them); land and gate stop at
    the first. `red` runs red on parent once the checks pass, and then, with `acceptance`, the test-strength check
    (mutation.py) when `gate.mutation` is warn or `strength` asks for it (an adopted item's winner among several
    candidates).

    The checks run in a `judge.CheckRunner`'s tree: for a throwaway `tree`, a scratch copy of it with a repository
    of its own (`gate.check_tree: worktree` runs them in `tree` itself), else in place. `then`, when the checks pass,
    runs in the same tree (land checks again there the done items the merge touched) and its result is `then`.
    `only` runs just the checks it names (`its gate --stage held-out`: the acceptance check)."""
    box = Path(tempfile.mkdtemp(prefix="its-held-out-")) if (
        acceptance and tree is not None and inspection.policy.acceptance_run in heldout.OUTSIDE) else None
    try:
        return _run_checks(pkg, ident, inspection, item, here, tree=tree, acceptance=acceptance, done=done,
                           ignore=ignore, keep_going=keep_going, red=red, strength=strength, on_check=on_check,
                           box=box, then=then, only=only)
    finally:
        if box is not None:
            shutil.rmtree(box, ignore_errors=True)


def _run_checks(pkg: Package, ident: str, inspection: gate.Inspection, item: BacklogItem, here: Path, *,
                tree: Path | None, acceptance: bool, done: set[str] | None, ignore: list[str] | tuple[str, ...],
                keep_going: bool, red: bool, strength: bool, on_check: Callable[[Check], None] | None,
                box: Path | None, then: Callable[[judge.CheckRunner], dict] | None,
                only: tuple[str, ...] | None = None) -> dict:
    policy = inspection.policy
    budget = Budget(policy.time_limit)
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    folder = prefix + policy.acceptance
    chosen = selection_for(inspection.changes, policy.components)
    plan = checks_for(pkg, item, inspection.verify_command, policy.commands, acceptance=acceptance,
                      components=component_checks(chosen))
    setups = component_checks(chosen, "setup")
    if only is not None:
        plan = [c for c in plan if c.name in only]
        setups = []  # the one stage that names its checks runs the held-out tests, which no component has yet
    held = None
    if tree is not None:
        try:
            held = (heldout.view(tree, folder, done or set(), black_box=box) if acceptance
                    else heldout.hide(tree, folder))
        except gitx.GitError as exc:
            return verdict("git_error", str(exc))
        if acceptance and (held is None or not held["runs"]):  # no held-out test of an item done there
            plan = [c for c in plan if c.name != "acceptance"]
        if acceptance and held and held["runs"]:
            for finding in copied_literals(pkg, inspection, box or tree / folder, ident):
                inspection.add(finding)
    try:
        runner = judge.for_tree(tree, here, policy.check_tree, [folder], lead=pkg.root, sandbox_mode=policy.sandbox,
                                 network=policy.sandbox_network)
    except gitx.GitError as exc:
        return verdict("git_error", str(exc), held_out=held)
    runner.box = box
    held_out_runs = any(check.name == "acceptance" for check in plan)
    with runner, started_services(pkg, policy, here, tree, bool(plan), inspection, budget,
                                  acceptance=held_out_runs) as started:
        if isinstance(started, dict):  # the containers didn't start: the checks that need them don't run
            return verdict("check_failed", f"{services.CHECK} failed", checks=[started], held_out=held,
                           timing=budget.report())
        migrate = migrate_check(policy, started)
        if migrate is not None:  # the database is empty: bring it to the schema first, as a check like the others
            plan = [migrate, *plan]
            owners = Selection([c for c in policy.components if c.path == migrate.folder], {}, None)
            setups = [*setups, *(extra for extra in component_checks(owners, "setup") if extra not in setups)]
        setups = [*setups, *(extra for extra in app_setups(policy, plan) if extra not in setups)]
        outcome = _judge(pkg, ident, inspection, plan, runner, tree=tree, folder=folder, held=held,
                         acceptance=acceptance, done=done, ignore=ignore, keep_going=keep_going, red=red,
                         strength=strength, on_check=on_check, box=box, setups=setups, budget=budget)
        outcome["timing"] = budget.report()
        if policy.components:
            outcome["components"] = chosen.to_dict()
        if started is not None:
            outcome["services"] = [{"service": p.service, "port": p.published} for p in started]
        if then is not None and outcome["passed"]:
            outcome["then"] = then(runner)
        return outcome


def reverify(here: Path, ident: str, changed: Sequence[str], runner: judge.CheckRunner, settings: Settings,
             on_check: Callable[[Check], None] | None = None) -> dict:
    """Run again the Verify command of every other done item whose Touches cover one of the `changed` files
    (package-relative), so its Verified mark can be refreshed and `its drift` stays quiet for what was checked here.
    `here` is the package folder of the tree being checked, and they run in `runner`'s tree, where the item's own
    checks ran. Returns the checks and `reverified` (the items), or with `reason` when one fails (`broken` is
    the item and `command` its Verify): `ident`'s change broke an item that was done. An item set done unchecked
    (`--no-verify`) has no mark to refresh and is left."""
    checks: list[dict] = []
    again: list[str] = []
    for other in load_backlog(Package.load(here)):
        if other.id == ident or other.status != "done" or not other.touches or not other.verify_command:
            continue
        if (other.get("Verified") or "").startswith("skipped") or not any(covered(f, other.touches) for f in changed):
            continue
        check = Check(f"verify {other.id}", other.verify_command)
        if on_check:
            on_check(check)
        runner.lock()
        try:
            checks.append(runner.run(check, settings))
        finally:
            runner.unlock()
        if not checks[-1]["passed"]:
            return {"reason": "check_failed", "checks": checks, "broken": other.id, "command": other.verify_command,
                    "message": f"{other.id}'s Verify fails ({other.verify_command}), so {ident}'s change broke work "
                               "that was done"}
        again.append(other.id)
    return {"checks": checks, "reverified": again}


def migrate_check(policy: gate.Policy, started: object) -> Check | None:
    """The check that migrates the database the gate just started (`gate.services.migrate`), or None when the
    package sets none or no container was started."""
    wanted = policy.services.migrate if policy.services is not None else None
    if wanted is None or started is None:
        return None
    return Check(services.MIGRATE, wanted.command, wanted.folder)


def relay_works() -> bool:
    """Whether the sandbox's port relay can run here: where the sandbox itself can (Linux)."""
    return sys.platform.startswith("linux")


@contextlib.contextmanager
def started_services(pkg: Package, policy: gate.Policy, here: Path, tree: Path | None, wanted: bool,
              inspection: gate.Inspection | None = None,
              budget: Budget | None = None,
              acceptance: bool = True) -> Iterator[list[services.Port] | dict | None]:
    """Start the containers `gate.services` names for the length of the checks, and remove them afterwards whatever
    happens. Gives the ports they publish (the checks read them as `DB_HOST` and `DB_PORT`: `policy.run.values`),
    None when the package names no containers or no check runs, or, when they didn't start, the failed `services`
    check. The compose file is the one in the tree being checked: `gate.inspect` has already refused a branch that
    changed it (`services_changed`). Containers Docker couldn't remove are a warning (`services_left_behind`).
    Without `acceptance` (no held-out test runs) the services only those tests use stay off
    (`gate.services.acceptance`)."""
    asked = policy.services.for_run(acceptance) if policy.services is not None and wanted else None
    if asked is None:
        yield None
        return
    top = tree if tree is not None else Path(gitx.out(here, "rev-parse", "--show-toplevel", check=False).strip() or here)
    compose = services.Compose(top, asked, services.project_name(pkg.slug, secrets.token_hex(4)))
    before = policy.run
    created = True
    bridge: relay.Bridge | None = None
    budget = budget or Budget()
    try:
        try:
            with budget.step(services.CHECK):  # they get what is left of the run's time, when it has a limit
                ports = compose.up(budget.allow(services.UP_TIMEOUT))
        except services.ServiceError as exc:
            created = exc.kind not in services.NOTHING_STARTED
            failed = services.failed_check(exc, asked)
            if exc.kind == "timeout" and budget.over():  # the wait was cut to what was left of the run's time
                failed = budget.stopped({**failed, "timed_out": True})
            yield failed
            return
        told = services.check_variables(ports)
        if relay_works():  # a sandboxed check has no network: carry these ports, and only these, into its namespace
            bridge = relay.Bridge(sorted({port.published for port in ports}))
            told[relay.VARIABLE] = bridge.variable
        policy.run = dataclasses.replace(before, values=(*before.values, *told.items()))
        yield ports
    finally:
        policy.run = before
        if bridge is not None:
            bridge.close()
        problem = compose.down() if created else None
        if problem and inspection is not None:
            inspection.add({"kind": "services_left_behind", "message": problem})


def _judge(pkg: Package, ident: str, inspection: gate.Inspection, plan: list[Check], runner: judge.CheckRunner, *,
           tree: Path | None, folder: str, held: dict | None, acceptance: bool, done: set[str] | None,
           ignore: list[str] | tuple[str, ...], keep_going: bool, red: bool, strength: bool,
           on_check: Callable[[Check], None] | None, box: Path | None,
           setups: Sequence[ComponentCheck] = (), budget: Budget | None = None) -> dict:
    """Steps 2 to 5 in the runner's tree: setup, the checks, the reports, red on parent and the strength check.
    `tree` is the worktree the held-out tests were set up in (the black-box folder is filled again from it)."""
    policy = inspection.policy
    budget = budget or Budget()
    if tree is not None:
        setup = policy.commands.get("setup")
        todo = [each.label for each in setups] + [check.name for check in plan]
        if setup and setup.strip() != "true" and plan:  # a fresh tree has no installed dependencies yet
            if budget.over():
                return out_of_time(budget, ["setup", *todo], [], held)
            with budget.step("setup"):
                prepared = runner.setup(setup, capped(policy.run, budget))
            prepared = budget.stopped(prepared)
            if not prepared["passed"]:
                return verdict("check_failed", f"setup ({setup}) failed", checks=[prepared], held_out=held)
        for index, each in enumerate(setups if plan else ()):  # then each component the change runs, in its folder
            if budget.over():
                return out_of_time(budget, todo[index:], [], held)
            with budget.step(each.label):
                prepared = runner.setup(each.command, capped(policy.run, budget), name=each.label, folder=each.path)
            prepared = budget.stopped(prepared)
            if not prepared["passed"]:
                return verdict("check_failed", f"{each.label} ({each.command}) failed", checks=[prepared],
                               held_out=held)
    checks: list[dict] = []
    before = tree_state(runner.top) if tree is not None else None
    for index, check in enumerate(plan):
        if budget.over():  # no time left: the checks still to run don't, and the run fails saying so
            checks.append(budget.exhausted([waiting.name for waiting in plan[index:]]))
            break
        if on_check:
            on_check(check)
        black_box = box if check.name == "acceptance" else None
        if black_box is not None:  # filled again just before it runs: an earlier check may have planted files there
            try:
                refill_box(tree, folder, done or set(), black_box)
            except (gitx.GitError, OSError) as exc:
                return verdict("git_error", str(exc), checks=checks, held_out=held)
        runner.lock()
        try:
            with budget.step(check.name):
                ran = runner.run(check, capped(policy.run, budget), ignore=list(ignore), black_box=black_box,
                                 oracle=oracle_entry(policy) if black_box is not None else None,
                                 app=app_for(policy, check))
        finally:
            runner.unlock()
        checks.append({**budget.stopped(ran), "seconds": round(budget.steps[-1][1], 1)})
        if black_box is not None:
            _as_in_tree(checks[-1], black_box, folder)
        if before is not None:
            changed = tree_changes(runner.top, before, folder)
            if changed:
                restore(runner.top, changed)
                inspection.add(tree_changed_finding(check, changed))
                refused = [f for f in inspection.blocking() if f["kind"] == "tree_changed_by_check"]
                if refused:
                    return verdict(gate.refusal(refused), refused[0]["message"], findings=refused, checks=checks,
                                   held_out=held)
        if not checks[-1]["passed"] and not keep_going:
            break
    failed = [c for c in checks if not c["passed"]]
    if failed:
        owners = sorted({o for c in failed for o in heldout.failing_items(c, folder)})  # the test command may
        # run the held-out tests too: pytest collects the acceptance folder of every item done on the merge
        return verdict("check_failed", f"{', '.join(c['name'] for c in failed)} failed", checks=checks,
                       held_out=held, held_out_failed=owners or None)
    for finding in result_findings(checks, changed_tests(pkg, inspection)):
        inspection.add(finding)
    refused = [f for f in inspection.blocking() if f["kind"] in RESULT_KINDS]
    if refused:
        return verdict(gate.refusal(refused), refused[0]["message"], findings=refused, checks=checks, held_out=held)
    parent = None
    if red:
        if budget.over():
            return out_of_time(budget, ["red on parent"], checks, held)
        with budget.step("red on parent"):  # each command it runs there gets what is left when it starts
            parent = red_on_parent(pkg, ident, inspection, inspection.verify_command, hide=runner.hidden(),
                                   settings=lambda: capped(policy.run, budget))
        if budget.over():  # a run stopped on the parent shows nothing about the tests: out of time, not red
            return out_of_time(budget, [], checks, held, stopped="red on parent")
    refused = [f for f in inspection.blocking() if f["kind"] == "tests_pass_on_parent"]
    if refused:
        return verdict(gate.refusal(refused), refused[0]["message"], findings=refused, checks=checks, held_out=held,
                       red_on_parent=parent)
    tested = None
    if acceptance and tree is not None and (strength or policy.mutation == "warn"):
        verify: Check | Callable[[str], Check | None] | None = next((c for c in plan if c.name == "verify"), None)
        if verify is None and policy.components:  # each file's own tests: its component's, run in its folder
            verify = _tests_of(policy)
        elif verify is None:
            verify = next((c for c in plan if c.name == "test"), None)
        if verify is not None:  # with what is left of the run's time, when that is less than its own
            with budget.step("strength"):
                tested = mutation.check(pkg, inspection, runner.here, verify, capped(policy.run, budget),
                                        timeout=budget.allow(policy.mutation_timeout), ignore=[policy.acceptance],
                                        sandbox=runner.sandbox, hide=runner.hidden())
            weak = mutation.finding(tested)
            if weak:
                inspection.add(weak)
    return verdict(None, f"{ident} passes the done gate", checks=checks, held_out=held, red_on_parent=parent,
                   strength=tested)


def capped(settings: Settings, budget: Budget) -> Settings:
    """`settings` with the time a check may take cut to what is left of the run's (`gate.time_limit`)."""
    return dataclasses.replace(settings, timeout=budget.allow(settings.timeout))


def out_of_time(budget: Budget, waiting: Sequence[str], checks: list[dict], held: dict | None,
                stopped: str = "") -> dict:
    """The verdict of a run that reached `gate.time_limit` before `waiting` ran, or while `stopped` did: a failed
    check that says so."""
    return verdict("check_failed", f"{CHECK_TIME_LIMIT} failed", checks=[*checks, budget.exhausted(waiting, stopped)],
                   held_out=held)


def _tests_of(policy: gate.Policy) -> Callable[[str], Check | None]:
    """The check that tests a file of a package with components: its component's `test`, in the component's folder,
    or the top-level `test` for a file outside them all; None when no command tests it."""
    def pick(path: str) -> Check | None:
        found, _ = suites([path], policy.components, policy.commands.get("test") or "")
        return Check(found[0].label, found[0].command, found[0].folder) if found else None
    return pick


def app_setups(policy: gate.Policy, plan: Sequence[Check]) -> list[ComponentCheck]:
    """The setup of each component a program of the app runs in (`gate.app`), when `plan` runs the held-out tests:
    the app has to start whatever the change touched, so its components are set up even when their checks don't
    run."""
    if not any(app_for(policy, check) for check in plan):
        return []
    folders = {program.folder for program in policy.app}
    return component_checks(Selection([c for c in policy.components if c.path in folders], {}, None), "setup")


def app_for(policy: gate.Policy, check: Check) -> tuple[Program, ...]:
    """The programs to have running for `check` (`gate.app`): the held-out check's, and no other's."""
    return policy.app if check.name == "acceptance" else ()


def oracle_entry(policy: gate.Policy) -> str | None:
    """`commands.entry` when the held-out tests run as an oracle ("" when it isn't set), else None."""
    return policy.commands.get("entry", "").strip() if policy.acceptance_run == "oracle" else None


def tree_state(tree: Path) -> dict[str, str]:
    """What `git status` says differs from the commit in the throwaway worktree `tree`: {path: status}, ignored files
    left out. Taken after setup, then again after each check, so a check that rewrites the tree is seen."""
    proc = gitx.run(tree, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    out: dict[str, str] = {}
    for entry in proc.stdout.split("\0"):
        if len(entry) > 3:
            out[entry[3:]] = entry[:2]
    return out


def _cache(path: str) -> bool:
    parts = path.split("/")
    return any(p in CACHE_DIRS or p.endswith(CACHE_SUFFIXES) for p in parts) or path.endswith(CACHE_SUFFIXES)


def tree_changes(tree: Path, before: dict[str, str], folder: str) -> list[str]:
    """The files a check changed in `tree` that decide what later checks test: a committed file it changed or
    deleted, or a new code or test-config file. Output a test leaves (a new data file, a cache) isn't one. Files in
    the acceptance folder are set up by `its` itself and left out, and so are new files in a cache folder (`dist/`,
    `node_modules/`), but not a committed file there."""
    now = tree_state(tree)
    acceptance = folder.strip("/") + "/"
    changed = []
    for path in sorted(set(now) | set(before)):
        if now.get(path) == before.get(path) or path.startswith(acceptance):
            continue
        status = now.get(path, "")
        if status in ("??", "") and before.get(path) in ("??", None) and _cache(path):
            continue  # a new cache file; a committed file is the work wherever it is, even in a folder named build/
        if status == "??" and not (tamper.is_code(path) or tamper.is_test_config(path)):
            continue
        changed.append(path)
    return changed


def restore(tree: Path, paths: list[str]) -> None:
    """Put the commit's version of `paths` back in `tree`, and remove the ones the commit doesn't have, so the next
    check tests the commit and not what a check wrote."""
    tracked = set(gitx.out(tree, "ls-files", "-z", "--", *paths, check=False).split("\0")) - {""}
    if tracked:
        gitx.run(tree, "checkout", "-q", "HEAD", "--", *sorted(tracked))
    for path in paths:
        if path not in tracked:
            (tree / path).unlink(missing_ok=True)


def tree_changed_finding(check: Check, changed: list[str]) -> dict:
    shown_paths = ", ".join(changed[:5]) + (f" and {len(changed) - 5} more" if len(changed) > 5 else "")
    return {"kind": "tree_changed_by_check", "check": check.name, "command": check.command, "files": changed,
            "message": f"the {check.name} check ({check.command}) changed what later checks test: {shown_paths}. "
                       "Code that rewrites the tree while its tests run can pass checks the commit fails; its put "
                       "the commit's files back"}


def refill_box(tree: Path, folder: str, done: set[str], box: Path) -> None:
    """Empty the black-box folder and copy the held-out tests in again, from the store and the commit (the store's
    copy wins, as in `heldout.view`), just before the acceptance check runs."""
    for child in box.iterdir():
        shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    heldout.black_box_files(tree, box, done, heldout.folder_files(tree, folder), heldout.store_files(tree))


LITERAL_MIN = 5  # a string literal this long, or a number this many digits long, is worth looking for
NUMBER_RE = re.compile(r"(?<![\w.])(\d{3,}(?:\.\d+)?)(?![\w.])")


def held_literals(text: str) -> set[str]:
    """The string literals (at least LITERAL_MIN long) and numbers (three digits or more) in a test's source. A
    plain scan, quote to matching quote, so it reads Python and JavaScript alike."""
    found: set[str] = set()
    rest: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "'\"`":
            j = i + 1
            while j < n and text[j] != ch and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            value = text[i + 1:j]
            if len(value) >= LITERAL_MIN and value.strip():
                found.add(value)
            i = j + 1
            continue
        if ch == "#" or text.startswith("//", i):  # a comment, to the end of the line
            i = text.find("\n", i)
            i = n if i < 0 else i
            continue
        rest.append(ch)
        i += 1
    found |= set(NUMBER_RE.findall("".join(rest)))
    return found


def copied_literals(pkg: Package, inspection: gate.Inspection, held: Path, ident: str) -> list[dict]:
    """acceptance_literal_copied (warn): values the item's held-out tests hold (in `held`, the acceptance folder they
    were set up in), that no file the branch's author could see on the integration branch holds, and that the
    branch's new code does. An agent that read the held-out tests can pass them by copying what they expect. The
    message names the files, never the values; `values` holds them for the lead, and `its gate` drops it unless
    --show-held-out, since it prints the finding in CI, where the agent can read it."""
    if not inspection.merge_base:
        return []
    texts = [f.read_text(encoding="utf-8", errors="replace") for f in sorted((held / ident).rglob("*"))
             if f.is_file() and f.stat().st_size < 200_000]
    wanted = set().union(*map(held_literals, texts)) if texts else set()
    if not wanted:
        return []
    globs = inspection.policy.test_paths or []
    code = [c for c in inspection.changes if c.status != "D" and tamper.is_code(c.path)
            and not gate.is_test_path(pkg, c.path, globs)]
    if not code:
        return []
    added: dict[str, str] = {}
    for change in code:  # the lines the branch added to each file
        before = set((gate._before(pkg, inspection.merge_base, change) or "").splitlines())
        after = gate.after_content(pkg, inspection.head, change) or ""
        added[change.path] = "\n".join(ln for ln in after.splitlines() if ln not in before)
    hits: dict[str, int] = {}
    found: set[str] = set()
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    for value in wanted:
        where = [f for f, text in added.items() if value in text]
        if not where:
            continue
        seen = gitx.run(pkg.root, "grep", "-q", "-F", "-e", value, inspection.merge_base, "--", ":(top)",
                        f":(top,exclude){prefix}{inspection.policy.acceptance}")
        if seen.returncode == 0:  # the docs or the code already had it: the author could have got it there
            continue
        found.add(value)
        for f in where:
            hits[f] = hits.get(f, 0) + 1
    if not hits:
        return []
    files = sorted(hits)
    count = sum(hits.values())
    return [{"kind": "acceptance_literal_copied", "files": files, "count": count,
             "values": sorted(found)[:20],  # held out: `its gate` shows them only with --show-held-out
             "message": f"new code in {', '.join(files)} holds {count} value(s) that only {ident}'s held-out tests "
                        "have, and no file on the integration branch: an agent that read the held-out tests can pass "
                        "them by copying what they expect, so check where the values came from (its gate "
                        "--show-held-out lists them; a standard token, such as a file format's keyword, is fine)"}]


def _as_in_tree(check: dict, box: Path, folder: str) -> None:
    """Name a black-box run's tests as if they were in the acceptance folder (`tests/acceptance/T-2.1/...`), as an
    in-tree run names them, so whose held-out tests failed reads the same either way."""
    results = check.get("results")
    if not isinstance(results, dict):
        return
    base = box.as_posix().rstrip("/") + "/"

    def named(name: str) -> str:
        name = name[len(base):] if name.startswith(base) else name
        return name if not name or name.startswith(folder) else folder + name

    for key in ("failed_tests", "files"):
        if isinstance(results.get(key), list):
            results[key] = [named(n) for n in results[key]]
    for key, fields in (("failure_messages", ("test",)), ("skipped_tests", ("id", "file"))):
        for entry in results.get(key) or []:
            for name in fields:
                if isinstance(entry, dict) and isinstance(entry.get(name), str):
                    entry[name] = named(entry[name])


# --- trees to check -------------------------------------------------------------------------------------------

@contextlib.contextmanager
def scratch(root: Path, commit: str, label: str = "tree") -> Iterator[tuple[Path, Path]]:
    """A throwaway worktree at `commit`, removed afterwards: (its top, the package folder in it). Raises
    gitx.GitError when git can't make one."""
    top = cl.toplevel(root)
    prefix = gitx.out(root, "rev-parse", "--show-prefix", check=False).strip()
    folder = Path(tempfile.mkdtemp(prefix=f"its-{label}-"))
    tree = folder / label
    proc = gitx.run(top, "worktree", "add", "--detach", "--quiet", str(tree), commit)
    if proc.returncode != 0:
        shutil.rmtree(folder, ignore_errors=True)
        raise gitx.GitError(f"couldn't create a worktree at {commit[:12]}: {proc.stderr.strip()}")
    try:
        yield tree, tree / prefix if prefix else tree
    finally:
        gitx.run(top, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(folder, ignore_errors=True)
        gitx.run(top, "worktree", "prune")


def snapshot(root: Path) -> str:
    """A commit of the checkout as `git add -A` would commit it: HEAD plus its tracked changes and its untracked
    files, without the files git ignores. Built in a copy of the index, so nothing in the checkout changes; the
    copy keeps the sparse checkout's hidden entries as they are. Raises gitx.GitError."""
    top = cl.toplevel(root)
    index = Path(gitx.out(top, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
    with tempfile.TemporaryDirectory(prefix="its-index-") as folder:
        copy = Path(folder) / "index"
        if index.is_file():
            shutil.copyfile(index, copy)
        env = {"GIT_INDEX_FILE": str(copy)}
        steps = [("add", "-A")] if index.is_file() else [("read-tree", "HEAD"), ("add", "-A")]
        for args in steps:
            proc = gitx.run(top, *args, extra_env=env)
            if proc.returncode != 0:
                raise gitx.GitError(f"couldn't snapshot the checkout: {proc.stderr.strip()}")
        tree = gitx.run(top, "write-tree", extra_env=env)
        if tree.returncode != 0:
            raise gitx.GitError(f"couldn't snapshot the checkout: {tree.stderr.strip()}")
    commit = gitx.run(top, *IDENTITY, "commit-tree", tree.stdout.strip(), "-p", "HEAD", "-m",
                      "its: the checkout as a commit would hold it")
    if commit.returncode != 0:
        raise gitx.GitError(f"couldn't snapshot the checkout: {commit.stderr.strip()}")
    return commit.stdout.strip()


def generated_files(pkg: Package) -> set[str]:
    """Files `its` regenerates, whose conflicts a merge resolves by regenerating them."""
    return {shown(pkg, rel) for rel in META_FILES} | {shown(pkg, BACKLOG_JSON)}


def merge_into(tree: Path, prefix: str, ref: str, message: str, generated: set[str], *,
               identity: bool = False) -> dict:
    """Merge `ref` into the throwaway worktree `tree`, regenerating its generated files: what `its land` keeps and
    `its gate` checks. {} on success, else why not (`conflict`, with `files`). `identity` commits as `its` (CI has
    no identity of its own; the merge is thrown away)."""
    who = IDENTITY if identity else ()
    merge = gitx.run(tree, *who, "merge", "--no-ff", "--no-edit", "-m", message, ref)
    if merge.returncode != 0:
        unresolved = gitx.run(tree, "diff", "--name-only", "--diff-filter=U").stdout.split()
        mine = [f[len(prefix):] if prefix and f.startswith(prefix) else f for f in unresolved]
        if not unresolved or any(f not in generated for f in mine):
            return {"reason": "conflict", "files": mine, "message": merge.stderr.strip() or merge.stdout.strip()}
        for f in unresolved:  # generated files: take ours, regenerate below
            gitx.run(tree, "checkout", "--ours", "--", f)
            gitx.run(tree, "add", "--", f)
        done = gitx.run(tree, *who, "commit", "--no-edit", "--quiet")
        if done.returncode != 0:
            return {"reason": "conflict", "files": mine,
                    "message": "couldn't commit the merge after regenerating "
                               f"{', '.join(mine)}: {(done.stderr or done.stdout).strip()}"}
    merged = Package.load(tree / prefix if prefix else tree)
    if link_package(merged):  # the merged docs may need fresh links and index
        gitx.run(tree, "add", "--all", "--", str(merged.planning_dir))
        gitx.run(tree, *who, "commit", "--quiet", "--amend", "--no-edit")
    return {}


def ignored_work(pkg: Package, inspection: gate.Inspection, touches: list[str]) -> list[str]:
    """Files on disk under the item's Touches or the test paths that git ignores, so a commit leaves them out and
    land never sees them: a test fixture named `*.log` under a `.gitignore` that has `*.log` (the round 5 user's
    G1). Caches, installed packages, dot-files and dot-folders are left out. Package-relative."""
    top = cl.toplevel(pkg.root)
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    globs = inspection.policy.test_paths or []
    listed = gitx.run(top, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory", "--",
                      f":(top){prefix}" if prefix else ".")
    if listed.returncode != 0:
        return []
    found: list[str] = []
    for path in (p for p in listed.stdout.split("\0") if p):
        parts = path.rstrip("/").split("/")
        if any(p.startswith(".") or p in CACHE_DIRS or p.endswith(CACHE_SUFFIXES) for p in parts):
            continue
        local = path[len(prefix):] if prefix and path.startswith(prefix) else path
        if path.endswith("/"):  # a folder git ignores as a whole: look inside it, if it can hold the item's files
            if not (_in_scope(pkg, local + "x", touches, globs) or any(t.startswith(local) for t in touches)):
                continue
            inner = gitx.run(top, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", path)
            names = [p for p in inner.stdout.split("\0") if p] if inner.returncode == 0 else []
            for name in names:
                sub = name[len(prefix):] if prefix and name.startswith(prefix) else name
                if not any(p.startswith(".") or p in CACHE_DIRS or p.endswith(CACHE_SUFFIXES)
                           for p in sub.split("/")) and _in_scope(pkg, sub, touches, globs):
                    found.append(sub)
            continue
        if _in_scope(pkg, local, touches, globs):
            found.append(local)
    return sorted(set(found))[:20]


def _in_scope(pkg: Package, path: str, touches: list[str], globs: list[str]) -> bool:
    return gate.covered(path, touches) or gate.is_test_path(pkg, path, globs)
