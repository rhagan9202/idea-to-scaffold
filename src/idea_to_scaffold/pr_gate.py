"""`its gate [REF]`: the done gate on any branch or pull request, for CI.

Agents that never run `its` (a vendor's cloud agent, a person, an IDE) push branches and open pull requests, and
neither the Stop hook nor `its done` runs there. `its land` gates those branches when they land; `its gate` gates
them earlier, in the pull request's CI, so the pull request shows red before anyone reviews it. Both run the whole
done gate with the rules from the integration branch, which the branch can't change: the scope and tamper checks,
the item's Verify, the test and lint commands, the item's held-out tests and red on parent. Land, and CI running
`its gate`, are the only gates that cover every surface: the hooks and `its done` are pre-checks an agent can skip.

The checks run on the merge of REF into the base, built in a throwaway worktree as `its land` builds it (the shared
pipeline, `pipeline.py`), so the checkout `its gate` runs in is never changed, and a branch is checked with what
landed on the base after it forked (G6). A branch that is behind gets a `stale_base` note; one that conflicts with
the base has no merge to check (`conflict`, exit 7). The item comes
from `--id`, else the branch: a claim branch (`its/T-2.1-...`), a branch adopted here (`its adopt`), a T-n.m in the
branch name (for HEAD in a pull request's CI, `GITHUB_HEAD_REF`), the item whose status the branch changes, or `[T-n.m]` in
its commit messages. A branch that names no item has nothing to gate and passes, unless `--require-item`. In a pull
request's CI the base is the branch it targets (`GITHUB_BASE_REF`), read from the remote when there is no local copy.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from pathlib import Path

from . import claims as cl
from . import gate, gitx, heldout, ledger, pipeline, trust
from .backlog import BACKLOG, load_backlog, parse_backlog
from .checks import Check
from .contract import EXIT_CHECK_FAILED, EXIT_NOT_LANDED, EXIT_OK, EXIT_REFUSED, SCHEMA, WorkError
from .package import Package
from .view import integration_branch, remote_of

ID_IN_NAME = re.compile(r"(?<![\w.-])(T-\d+\.\d+)(?![\d.])")  # claude/T-2.1-store, T-2.1/store
TAG_RE = re.compile(r"\[(T-\d+\.\d+)\]")  # `[T-2.1] add the store` in a commit message
STARTED = ("in-progress", "blocked", "done")  # statuses an agent's branch sets on its item


def resolve_ref(pkg: Package, ref: str) -> str:
    """The commit `ref` names: a ref, a branch, or the remote's copy of a branch. Raises `no_branch`."""
    root = pkg.root
    remote = remote_of(pkg)
    for name in (ref, f"refs/remotes/{remote}/{ref}" if remote else None):
        if name:
            sha = gitx.out(root, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", check=False).strip()
            if sha:
                return sha
    raise WorkError("no_branch", f"there is no branch or commit {ref} here", details={"branch": ref})


def base_of(pkg: Package, base: str | None) -> str:
    """The ref the gate compares against and reads its rules from: `base`, else the branch a pull request targets
    (`GITHUB_BASE_REF`), else the integration branch; the remote's copy when there is no local one."""
    name = base or os.environ.get("GITHUB_BASE_REF") or integration_branch(pkg)
    resolved = cl.resolve_base(pkg.root, name, remote_of(pkg))
    if resolved is None and cl.ref_exists(pkg.root, name):
        resolved = name
    if resolved is None:
        raise WorkError("no_base", f"there is no {name} here to gate against; fetch it (CI: actions/checkout with "
                        "fetch-depth: 0), or name one with --base")
    return resolved


def guard_base(pkg: Package, base_ref: str) -> None:
    """Land's two guards, where `its` has a record to go by: the lead's checkout, not a fresh CI clone (round 6 T4,
    T5). The gate checks a merge out (git runs a smudge filter the repository's config names) and reads its rules
    from the base (which an agent's worktree can move, with a waiver on it). So refuse `repo_config_changed` and
    `base_untrusted` as land does. With nothing recorded for the base there is nothing to say what is trusted; the
    config is still checked as land checks it on first use, except in CI (`CI` or `GITHUB_ACTIONS` set), where the
    clone is fresh and the checkout action writes config of its own."""
    remote = remote_of(pkg)
    name = base_ref.split("/", 1)[1] if remote and base_ref.startswith(f"{remote}/") else base_ref
    root = pkg.root
    left = None
    try:
        recorded = bool(trust.tips(root, name, strict=True))
        if not recorded and (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
            return
        changed = trust.config_changes(root)
        if recorded and not changed:
            left = trust.untrusted(root, name, base_ref, remote)
    except trust.RecordUnreadable as exc:
        raise WorkError("trust_record_unreadable", f"its can't tell which of {name}'s commits it trusts: {exc}; look "
                        f"at {name}, then run its land --accept-base", EXIT_NOT_LANDED,
                        {"integration_branch": name}) from exc
    except gitx.GitError as exc:
        raise WorkError("git_error", f"couldn't read {name}'s history: {exc}") from exc
    if changed:
        raise WorkError(
            "repo_config_changed",
            f"the repository's git config names programs or remotes that its hasn't seen ({', '.join(changed[:5])}"
            f"{', ...' if len(changed) > 5 else ''}), and git would run them when the gate checks the merge out; look "
            "at them (git config --list --show-scope), then run its land --accept-base if they are yours",
            EXIT_NOT_LANDED, {"keys": changed})
    if left:
        raise WorkError(
            "base_untrusted",
            f"{name} has {len(left)} commit(s) that its didn't make and that aren't pushed ({left[0]}"
            f"{', ...' if len(left) > 1 else ''}), and the gate reads its rules from {name}; look at them (git log "
            f"{name}), then run its land --accept-base if they are yours", EXIT_NOT_LANDED,
            {"integration_branch": name, "commits": left})


def branch_of(pkg: Package, ref: str) -> str | None:
    """The branch name REF stands for: the branch itself, or for HEAD the pull request's source branch in CI
    (`GITHUB_HEAD_REF`, since the checkout there is detached), else the branch checked out. A ref named outright is
    never renamed by the environment."""
    if ref == "HEAD":
        return os.environ.get("GITHUB_HEAD_REF") or cl.current_branch(pkg.root)
    if _is_pr_head(pkg, ref) and os.environ.get("GITHUB_HEAD_REF"):
        return os.environ["GITHUB_HEAD_REF"]
    for prefix in ("refs/heads/", "refs/remotes/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def _pull_request() -> dict:
    """The pull request of the GitHub Actions event (the event file `GITHUB_EVENT_PATH`), or {}."""
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        return {}
    try:
        event = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    pull = event.get("pull_request") if isinstance(event, dict) else None
    return pull if isinstance(pull, dict) else {}


def _is_pr_head(pkg: Package, ref: str) -> bool:
    """Whether REF is the event's pull request head commit: the trusted workflow (`pull_request_target`) checks out
    the base and gates the head by its commit, so the branch and title are the pull request's, as for HEAD."""
    sha = (_pull_request().get("head") or {}).get("sha")
    if not isinstance(sha, str) or not sha:
        return False
    return gitx.run(pkg.root, "rev-parse", "--verify", "--quiet", ref + "^{commit}").stdout.strip() == sha


def pr_title() -> str | None:
    """The pull request's title in GitHub Actions (from the event file `GITHUB_EVENT_PATH`), or None."""
    title = _pull_request().get("title")
    return title if isinstance(title, str) else None


def find_items(pkg: Package, base: str, head: str, branch: str | None,
               title: str | None = None) -> tuple[list[str], str | None]:
    """Which item a branch is for, and how that was found. Only items in the base's backlog count. `title` is the
    pull request's title, whose `[T-n.m]` names the item when the branch name doesn't (`copilot/fix-12`)."""
    root = pkg.root
    text = cl.read_at(root, base, pkg.path_of(BACKLOG))
    planned = {i.id: i for i in parse_backlog(text)} if text else {}
    if branch:
        ident = cl.item_of_branch(branch) or cl.item_of_branch(branch.split("/", 1)[-1])
        if ident in planned:
            return [ident], "claim_branch"
        adopted = sorted({c.id for c in cl.list_claims(root) for x in c.candidates
                          if branch in (x.get("name"), x.get("ref"), f"{x.get('remote')}/{x.get('name')}")})
        if adopted:
            return adopted, "adopted"
        named = sorted(set(ID_IN_NAME.findall(branch)) & set(planned))
        if named:
            return named, "branch_name"
    titled = sorted(set(TAG_RE.findall(title or "")) & set(planned))
    if titled:
        return titled, "pr_title"
    fork = gitx.out(root, "merge-base", base, head, check=False).strip()
    after = cl.read_at(root, head, pkg.path_of(BACKLOG))
    if fork and after:
        before = {i.id: i.status for i in parse_backlog(cl.read_at(root, fork, pkg.path_of(BACKLOG)) or "")}
        moved = sorted(i.id for i in parse_backlog(after)
                       if i.id in planned and i.status in STARTED and i.status != before.get(i.id))
        if moved:
            return moved, "backlog"
    log = gitx.out(root, "log", "--format=%B", f"{base}..{head}", check=False)
    tagged = sorted(set(TAG_RE.findall(log)) & set(planned))
    if tagged:
        return tagged, "commit_tags"
    return [], None


STAGES = ("all", "changes", "held-out")  # its gate --stage: what of the gate runs (a CI job each)


def gate_ref(pkg: Package, ref: str = "HEAD", *, base: str | None = None, ident: str | None = None,
             require_item: bool = False, verify: bool = True, show_held_out: bool = False,
             on_check: Callable[[str, Check], None] | None = None, stage: str = "all") -> dict:
    """Run the done gate and the item's checks on `ref` against `base`, with the base's rules, changing nothing.
    A failed held-out check is cut down to counts unless `show_held_out`.

    `stage` splits it for a CI workflow of two jobs (phase 20): `changes` is everything but the held-out tests (the
    diff's findings, Verify, test, lint, the reports, red on parent), run where the store isn't; `held-out` the
    diff's findings and the held-out tests alone, run in a second job that fetches the store, after the first
    passed. `all` (the default) is both, in one run."""
    if not cl.in_git(pkg.root):
        raise WorkError("not_git", "its gate needs a git repository")
    base_ref = base_of(pkg, base)
    guard_base(pkg, base_ref)
    head = resolve_ref(pkg, ref)
    branch = branch_of(pkg, ref)
    ids, found_by = ([ident], "--id") if ident else find_items(pkg, base_ref, head, branch,
                                                                pr_title() if ref == "HEAD" or _is_pr_head(pkg, ref) else None)
    out = {"schema": SCHEMA, "ok": True, "ref": ref, "head": head, "base": base_ref, "branch": branch,
           "id": None, "found_by": found_by, "passed": True, "reason": None, "findings": [], "warnings": [],
           "checks": [], "held_out": None, "red_on_parent": None, "strength": None}
    if not ids:
        out.update(passed=not require_item, reason="no_item",
                   message=f"{branch or ref} names no backlog item, so " + (
                       "it wasn't gated. " if require_item else "there is nothing to gate; ") +
                   "Name the item with a T-n.m in the branch name, [T-n.m] in the pull request's title or a commit "
                   "message, or --id" + (". A person can still merge it after reading the whole change" if require_item
                                          else ""))
        return out
    if len(ids) > 1:
        raise WorkError("which_item", f"{branch or ref} could be for {', '.join(ids)}; name the one to gate with --id",
                        details={"candidates": ids, "found_by": found_by})
    ident = ids[0]
    out["id"] = ident
    try:
        inspection = gate.inspect(pkg, ident, base_ref, head=head)
    except gate.GateError as exc:
        raise WorkError("gate_error", f"{ident} can't be gated: {exc}", details={"id": ident}) from exc
    if inspection.planned is None:
        raise WorkError("not_found", f"{ident} isn't in {base_ref}'s backlog", details={"id": ident})
    out["policy_source"] = inspection.policy.source
    closed = _closed(inspection, base_ref)
    if closed:
        out.update(closed)
    else:
        out = {**out, **_run(pkg, ident, inspection, base_ref, head, branch, verify=verify and pkg.repo_layout,
                             on_check=on_check, stage=stage)}
    out["stage"] = stage
    failed = not out["passed"] and out["reason"] in ledger.FAILURES
    why = out["findings"] or [{"message": out["message"]}]
    try:
        ledger.record(pkg, ident, "gate", "passed" if out["passed"] else out["reason"], branch=branch, head=head,
                      findings=sorted({f["kind"] for f in out["findings"]}) or None,
                      checks=[c["name"] for c in out["checks"] if not c["passed"]] or None,
                      attempt=len(ledger.failures(pkg, ident)) + 1 if failed else None,
                      **(ledger.failure_fields(out["checks"], why, acceptance=inspection.policy.acceptance)
                         if failed else {}))
    except (OSError, gitx.GitError):
        pass
    if not show_held_out:
        for key in ("findings", "warnings"):
            out[key] = [{k: v for k, v in f.items() if k != "values"} if f.get("kind") == "acceptance_literal_copied"
                        else f for f in out.get(key) or []]
        folder = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip() + inspection.policy.acceptance
        acceptance = inspection.policy.acceptance
        out["checks"] = [heldout.redacted(c, folder, acceptance) if heldout.shows_held_out(c, folder, acceptance)
                         else c for c in out["checks"]]
        for key in ("findings", "warnings"):
            for i, f in enumerate(out.get(key) or []):
                hidden = _without_held_out_names(f, folder, acceptance)
                if hidden is not f:
                    if out.get("message") == f.get("message"):
                        out["message"] = hidden["message"]
                    out[key][i] = hidden
    return out


def _without_held_out_names(finding: dict, folder: str, acceptance: str) -> dict:
    """A test-report finding (`failures_hidden`, `tests_skipped`) without the names of held-out tests, which a CI
    log would show the agent: the count stays. The finding itself when it names none."""
    tests = finding.get("tests")
    if finding.get("kind") not in ("failures_hidden", "tests_skipped") or not isinstance(tests, list) or not tests:
        return finding
    held = tests if finding.get("check") == "acceptance" else heldout.held_out_tests(tests, (folder, acceptance))
    if not held:
        return finding
    rest = [t for t in tests if t not in held]
    what = "failed or errored" if finding["kind"] == "failures_hidden" else "skipped"
    message = (f"{finding.get('check')} reported {len(held)} {what} held-out test(s), whose names are hidden"
               + (f", and {', '.join(rest[:5])}" if rest else "")
               + ("; it exited 0, so something changed the exit status" if finding["kind"] == "failures_hidden"
                  else "") + "; the lead sees them with its gate --show-held-out")
    return {**finding, "tests": rest, "held_out_hidden": len(held), "message": message}


def _closed(inspection: gate.Inspection, base: str) -> dict | None:
    """The refusal for an item no branch can be for: done or dropped on the base, or with no Touches to hold the
    branch to. None when the item can be gated."""
    item = inspection.planned
    if item.status in ("done", "dropped"):
        return _verdict(inspection, f"item_{item.status}",
                        f"{item.id} is {item.status} on {base}, so a branch can't be for it: its work has "
                        + ("landed" if item.status == "done" else "been dropped")
                        + ". New work needs a new item (its propose), or name the item it is for with --id")
    if not item.touches:
        return _verdict(inspection, "no_touches",
                        f"{item.id} has no Touches on {base}, so the gate can't tell which files the branch may "
                        f"change. The lead gives it a Touches line on {base}, then the gate can run")
    return None


def _run(pkg: Package, ident: str, inspection: gate.Inspection, base: str, head: str, branch: str | None, *,
         verify: bool, on_check: Callable[[str, Check], None] | None, stage: str = "all") -> dict:
    """The diff's findings, then the checks on the merge of `head` into `base`, built in a throwaway worktree as
    `its land` builds it: a branch is checked with what landed after it forked, not only its own tip (G6)."""
    refused = pipeline.refusal(inspection)
    if refused:
        return _verdict(inspection, refused["reason"], refused["message"], refused["findings"])
    root = pkg.root
    behind = int(gitx.out(root, "rev-list", "--count", f"{head}..{base}", check=False).strip() or 0)
    merge = {"base": gitx.out(root, "rev-parse", base, check=False).strip() or None, "head": head, "behind": behind}
    if behind:
        inspection.add({"kind": "stale_base", "behind": behind,
                        "message": f"{branch or head[:10]} is {behind} commit(s) behind {base}; the gate checked it "
                                   f"merged into {base}, as land will, so merge {base} into it to see the same "
                                   "result where you work"})
    if not verify:
        return {**_verdict(inspection, None, f"{ident} passes the done gate's checks of the change (no commands ran)"),
                "checks_skipped": "--no-verify" if pkg.repo_layout else "this is a planning package", "merge": merge}
    prefix = gitx.out(root, "rev-parse", "--show-prefix", check=False).strip()
    try:
        with pipeline.scratch(root, merge["base"] or base, "gate") as (tree, here):
            merged = pipeline.merge_into(tree, prefix, head, f"its gate: {ident} merged into {base}",
                                         pipeline.generated_files(pkg), identity=True)
            if merged:
                files = merged.get("files") or []
                return {**_verdict(inspection, "conflict",
                                   f"{branch or head[:10]} conflicts with {base}" + (f" in {', '.join(files)}" if files
                                                                                      else "")
                                   + f", so there is no merge to check; merge {base} into it and resolve them"),
                        "files": files, "merge": merge}
            done = heldout.done_ids(load_backlog(Package.load(here))) | {ident}  # the gated item counts as done
            outcome = pipeline.run_checks(pkg, ident, inspection, inspection.planned, here, tree=tree,
                                          acceptance=stage != "changes", done=done, red=stage != "held-out",
                                          only=("acceptance",) if stage == "held-out" else None,
                                          on_check=(lambda c: on_check(ident, c)) if on_check else None,
                                          then=None if stage == "held-out" else lambda runner: pipeline.reverify(
                                              here, ident, [change.path for change in inspection.changes], runner,
                                              inspection.policy.run,
                                              (lambda c: on_check(ident, c)) if on_check else None))
    except gitx.GitError as exc:
        raise WorkError("git_error", f"couldn't check {ident} merged into {base}: {exc}") from exc
    if outcome["reason"] == "git_error":
        raise WorkError("git_error", outcome["message"])
    others = outcome.get("then") or {}
    outcome["checks"] = outcome["checks"] + others.get("checks", [])
    if "reason" in others:  # a done item the branch changed no longer passes its Verify: a branch can't vouch for it
        outcome.update(reason=others["reason"], message=others["message"])
    message = outcome["message"]
    if outcome["reason"] == "check_failed" and outcome.get("held_out_failed"):
        message += f": the held-out tests of {', '.join(outcome['held_out_failed'])}"
    out = {**_verdict(inspection, outcome["reason"], message, outcome["findings"]), "checks": outcome["checks"],
           "held_out": outcome.get("held_out"), "red_on_parent": outcome.get("red_on_parent"),
           "strength": outcome.get("strength"), "merge": merge, "reverified": others.get("reverified", [])}
    if outcome.get("held_out_failed"):
        out["held_out_failed"] = outcome["held_out_failed"]
    if outcome.get("components"):
        out["components"] = outcome["components"]
    if outcome.get("services"):
        out["services"] = outcome["services"]
    if outcome.get("timing"):
        out["timing"] = outcome["timing"]
    return out


def exit_code(payload: dict) -> int:
    """What `its gate` exits with: 0 when it passed, 5 when a check failed (the work isn't right yet), 7 when the
    branch conflicts with its base (there is no merge to check), 12 when the gate refused the change itself (or
    found no item with `--require-item`)."""
    if payload["passed"]:
        return EXIT_OK
    return {"check_failed": EXIT_CHECK_FAILED, "conflict": EXIT_NOT_LANDED}.get(payload["reason"], EXIT_REFUSED)


def _verdict(inspection: gate.Inspection, reason: str | None, message: str, findings: list[dict] | None = None) -> dict:
    return {"passed": reason is None, "reason": reason, "message": message, "findings": findings or [],
            "warnings": inspection.warnings}
