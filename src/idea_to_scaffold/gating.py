"""Where the done gate compares a branch, and how it refuses: the integration branch's ref and the fork point,
the inspection, red on parent (do the new tests fail without the change?), and the refusal error."""
from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import claims as cl
from . import gate, gitx, trust
from .checks import (
    RESULT_KINDS,
    Check,
    Settings,
    run_check,
)
from .components import Suite, suites
from .contract import (
    WorkError,
)
from .package import Package
from .sandbox import for_lead
from .view import integration_branch, remote_of


def red_on_parent(pkg: Package, ident: str, inspection: gate.Inspection, verify_command: str | None, *,
                  hide: list[Path] = (), settings: Callable[[], Settings] | None = None) -> dict | None:
    """Run the branch's new and changed tests against the code they forked from. A test that passes there doesn't
    show that the change does anything, so that is a finding (`tests_pass_on_parent`). Only a failed test counts as
    red: a run that fails only because the tests can't be collected on the parent (an ImportError of what the change
    adds) shows nothing either way, so it is `red: false` with a note (`red_by_import_only`), and whether the tests
    assert anything is for `test_without_assertion` to say (G5).

    The parent is checked out in a throwaway worktree, the branch's versions of its changed test files are copied
    in, `commands.setup` runs, then the item's Verify command (or `commands.test` when Verify isn't a command). It
    passing is the finding; failing, or not running, is what a real change looks like. Returns what was run, or None
    when the check is off or there is nothing to run. `settings` gives the settings each command runs with, asked
    for as it starts (the gate cuts each one's time to what is left of the run's: `gate.time_limit`); the policy's
    own when it isn't given."""
    policy = inspection.policy
    current = settings or (lambda: policy.run)
    if policy.mode("tests_pass_on_parent") == "off" or not inspection.merge_base or not cl.in_git(pkg.root):
        return None
    kind = (inspection.planned.get("Kind") or "").strip().lower() if inspection.planned else ""
    if kind.strip("`") == "test-only":
        return {"ran": False, "reason": "the item is Kind: test-only, so its tests are meant to pass on the parent",
                "files": []}
    globs = policy.test_paths or []
    tests = [c for c in inspection.changes if c.status != "D" and gate.is_test_path(pkg, c.path, globs)
             and not gate.covered(c.path, [policy.acceptance])
             and not gate.moved_as_is(pkg, inspection.merge_base, inspection.head, c)]
    files = [c.path for c in tests]
    if verify_command:  # the item's own command runs them all, from the root
        runs = [Suite("verify", verify_command, "", "", tuple(files))] if verify_command.strip() != "true" else []
        left: list[str] = []
    else:  # each component's test command runs the tests in its folder, the top-level one the rest
        runs, left = suites(files, policy.components, policy.commands.get("test") or "")
    command = ", ".join(dict.fromkeys(run.command for run in runs))
    if not tests or not runs:
        return {"ran": False, "reason": "no test changed" if not tests else "no Verify or test command",
                "files": files}
    top = cl.toplevel(pkg.root)
    prefix = gate.run_git(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    scratch = Path(tempfile.mkdtemp(prefix="its-parent-"))
    tree = scratch / "parent"
    ran: list[tuple[Suite, dict]] = []
    skipped: list[tuple[Suite, str]] = []
    try:
        gate.run_git(top, "worktree", "add", "--detach", "--quiet", str(tree), inspection.merge_base)
        for change in tests:
            text = gate.after_content(pkg, inspection.head, change)
            if text is None:
                continue
            target = tree / change.git_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        here = tree / prefix if prefix else tree
        # the parent tree is a worktree linked to the lead's git folder, which its git commands need (`git`)
        box = for_lead(policy.sandbox, pkg.root, network=policy.sandbox_network, also=list(hide), keep=[tree],
                       git=True)
        setup = policy.commands.get("setup")
        if setup and setup.strip() != "true":
            prepared = run_check(Check("setup", setup), here, current(), sandbox=box, network=True)
            if box is not None and box.refusal():
                return {"ran": False, "reason": box.refusal(), "files": files, "command": command}
            if not prepared["passed"]:
                return {"ran": False, "reason": "setup failed on the parent", "files": files, "command": command}
        if box is not None and box.refusal():
            return {"ran": False, "reason": box.refusal(), "files": files, "command": command}
        for run in runs:
            where = here / run.folder if run.folder else here
            if run.setup:
                name = run.label.replace(":test", ":setup")
                if not run_check(Check(name, run.setup), where, current(), sandbox=box, network=True)["passed"]:
                    skipped.append((run, f"{name} failed on the parent"))
                    continue
            ran.append((run, run_check(Check("verify", run.command), where, current(), sandbox=box)))
    except gate.GateError as exc:
        return {"ran": False, "reason": str(exc), "files": files}
    finally:
        gitx.run(top, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(scratch, ignore_errors=True)
    by_suite = [{"label": run.label, "command": run.command, "folder": run.folder, "files": list(run.files),
                 "ran": True, "passed_on_parent": result["passed"], "exit_code": result["exit_code"]}
                for run, result in ran]
    by_suite += [{"label": run.label, "command": run.command, "folder": run.folder, "files": list(run.files),
                  "ran": False, "reason": why} for run, why in skipped]
    more: dict = {"runs": by_suite} if policy.components and not verify_command else {}
    if left:
        more["not_run"] = left
    if not ran:
        return {"ran": False, "reason": skipped[0][1], "files": files, "command": command, **more}
    files = [f for run, _ in ran for f in run.files]
    failing = [result for _, result in ran if not result["passed"]]
    if not failing:
        inspection.add({
            "kind": "tests_pass_on_parent", "files": files, "command": command,
            "message": f"the branch's new or changed tests ({', '.join(files)}) also pass on the code before the "
                       f"change ({inspection.merge_base[:10]}), so they don't show {ident} works"})
    errors = [_collection_errors(result) for result in failing]
    import_only = bool(failing) and all(errors)
    if import_only:  # nothing failed: the tests couldn't be collected (an import of what the change adds)
        inspection.add({
            "kind": "red_by_import_only", "files": files, "command": command, "errors": sum(errors),
            "message": f"the branch's new or changed tests ({', '.join(files)}) fail on the code before the change "
                       f"only because they can't be collected there ({sum(errors)} error(s), no failed test), "
                       "which shows the change adds what they import, not that they check what it does"})
    return {"ran": True, "passed_on_parent": not failing, "command": command, "files": files,
            "exit_code": (failing or [ran[0][1]])[0]["exit_code"], "red": bool(failing) and not import_only,
            "import_only": import_only, **more}


def _collection_errors(result: dict) -> int:
    """How many errors a failed test run had when no test failed (the tests couldn't be collected), else 0."""
    summary = result.get("results") or {}
    return int(summary.get("errors") or 0) if summary.get("report") and not summary.get("failed") else 0


def changed_tests(pkg: Package, inspection: gate.Inspection) -> set[str]:
    """The test files the branch adds or changes, package-relative, by the integration branch's test_paths (a test
    only moved isn't changed)."""
    globs = inspection.policy.test_paths or []
    return {c.path for c in inspection.changes if c.status != "D" and gate.is_test_path(pkg, c.path, globs)
            and not (inspection.merge_base and gate.moved_as_is(pkg, inspection.merge_base, inspection.head, c))}


def gate_target(pkg: Package, ident: str) -> tuple[str | None, str | None]:
    """What the gate compares `ident`'s work with: the integration branch's ref, plus the fork point when the item
    is being worked on the integration branch itself (a plain `its start`).

    On a claim branch the integration branch is the one recorded when the claim was made, so editing
    `integration_branch` in the branch's own package.yaml can't point the gate at the branch itself."""
    if not cl.in_git(pkg.root):
        return None, None
    name = integration_branch(pkg)
    here = cl.current_branch(pkg.root)
    claim_id = cl.item_of_branch(here) or cl.claim_of_worktree(pkg.root)
    if claim_id:
        name = cl.claim_entry(pkg.root, claim_id).get("integration_branch") or name
    remote = remote_of(pkg) or "origin"
    ref = cl.resolve_base(pkg.root, name, remote)
    if ref is None:
        return None, None
    if claim_id and here and (name == here or ref in (here, f"{remote}/{here}")):
        raise WorkError("gate_error", f"{ident} can't be checked: the integration branch ({name}) is this claim's own "
                        "branch; set integration_branch in package.yaml to the branch work lands on",
                        details={"id": ident})
    fork = None
    if here is not None and here == name:
        fork = cl.fork_of(pkg.root, ident)
        if fork and not gitx.ok(pkg.root, "merge-base", "--is-ancestor", fork, "HEAD"):
            raise WorkError("gate_error", f"{ident} can't be checked: the commit it started from ({fork[:10]}) is no "
                            f"longer in {name}'s history; start it again", details={"id": ident})
    return ref, fork


def inspect_item(pkg: Package, ident: str) -> gate.Inspection:
    """Run the gate's comparison for an item, refusing (never passing) when git can't answer."""
    ref, fork = gate_target(pkg, ident)
    waiver_ref = trust.last_waiver(pkg.root, integration_branch(pkg), fork) if fork else None
    try:
        return gate.inspect(pkg, ident, ref, fork=fork, waiver_ref=waiver_ref, setup_files=cl.setup_of(pkg.root, ident))
    except gate.GateError as exc:
        raise WorkError("gate_error", f"{ident} can't be checked: {exc}", details={"id": ident}) from exc


def gate_error(ident: str, blocking: list[dict], inspection: gate.Inspection,
               checks: list[dict] | None = None) -> WorkError:
    """The refusal for findings that aren't allowed: test changes first, since they matter most. `checks` are the
    checks that ran, for a refusal that comes from what their test reports say."""
    code = gate.refusal(blocking)
    group = {"test_changes": gate.TEST_KINDS, "dependency_changes": gate.DEPENDENCY_KINDS}.get(code, ())
    worst = [f for f in blocking if f["kind"] in group] or blocking
    if worst[0]["kind"] in RESULT_KINDS:
        fix = ("Make the tests run to the end and report honestly (look for code that exits early, skips, or rewrites "
               "results)")
    elif worst[0]["kind"] == "no_changes":
        fix = "Make the change the item asks for, then run its done again"
    else:
        fix = "Undo that change"
    message = (f"{ident} is not done: {worst[0]['message']}"
               + (f" (and {len(blocking) - 1} more)" if len(blocking) > 1 else "")
               + f". {fix}; if you can't finish without it, run its block {ident} --reason '...' and "
                 "a person will decide")
    details = {"id": ident, **inspection.to_dict(), "findings": blocking,
               "warnings": [f for f in inspection.findings if f not in blocking]}
    if checks is not None:
        details["checks"] = checks
    return WorkError(code, message, details=details)
