"""`its land`: the landing lane. Finished claim branches are merged into the integration branch one at a time, and
the checks run on each merged result before the next one lands.

Each branch passing its own checks doesn't mean the merge of several does: two branches can each be green and
still break each other. So `land` merges one branch, runs the item's Verify plus the test and lint commands on
the merged tree, and keeps the merge only if they pass; otherwise it undoes the merge and moves on. Main only
ever advances to a state that was tested as a whole.

A branch is ready to land when its item is `done` on the branch (its agent ran `its done`). Branches land in
backlog order, and an item lands only once its dependencies are done on the integration branch.

An adopted claim (`its adopt`) has candidates instead: branches a vendor's agent made, where the item isn't done
because nobody ran `its done` there. Land runs the whole done gate on each candidate in turn (the scope and tamper
checks, Verify, test and lint, the held-out tests of the item, and red on parent), lands the first that passes with
the item set done in the merge commit, and leaves the others (`not_chosen`). So when several agents tried the
item, the held-out tests pick the one that lands.

Land is where the gate is enforced, so it first checks that the integration branch itself holds only commits `its`
trusts (`trust.py`): an agent can move main from its worktree, and main holds the gate's rules. While it holds a
commit that is neither pushed nor made by `its`, land refuses (`base_untrusted`) until a person accepts it
(`--accept-base`). Findings are waived only by a Waiver on the integration branch's copy of the item (`its waive`).
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path

from . import claims as cl
from . import gate, gitx, heldout, judge, ledger, pipeline, trust
from . import review as reviews
from .backlog import BACKLOG, BacklogItem, blocked_by, load_backlog, load_proposals, parse_backlog, set_field
from .checks import Check
from .contract import EXIT_NOT_LANDED, SCHEMA, WorkError
from .locking import holding_lock
from .mirror import refresh_mirror
from .package import Package
from .touches import covered
from .verified import SKIPPED_MARK, touches_hash_at
from .view import integration_branch, remote_of, shown


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return gitx.run(cwd, *args)


def _item_at(pkg: Package, ref: str, ident: str) -> BacklogItem | None:
    text = cl.read_at(pkg.root, ref, pkg.path_of(BACKLOG))
    if text is None:
        return None
    return next((i for i in parse_backlog(text) if i.id == ident), None)


Option = tuple[str, "dict | None"]  # the ref to merge, and the adopted candidate it is (None for the claim branch)


def _candidates(pkg: Package, base: str, ids: list[str] | None, *,
                fetch: bool = False) -> tuple[list[tuple[cl.Claim, list[Option]]], list[dict]]:
    """Claims that are ready to land, in backlog order, each with what to try merging (its branch, or an adopted
    claim's candidates in the order they were adopted), and why the named ones that aren't are skipped."""
    items = load_backlog(pkg)
    order = {item.id: n for n, item in enumerate(items)}
    closed = {i.id for i in items if i.status in ("done", "dropped")}
    claims = [c for c in cl.list_claims(pkg.root, closed, set(order)) if not c.finished and not c.orphaned]
    skipped: list[dict] = []
    if ids:
        known = {c.id for c in claims}
        for ident in ids:
            if ident not in known:
                skipped.append({"id": ident, "reason": "no_claim",
                                "message": f"{ident} has no unmerged claim branch to land"})
        claims = [c for c in claims if c.id in ids]
    ready: list[tuple[cl.Claim, list[Option]]] = []
    for claim in sorted(claims, key=lambda c: order.get(c.id, len(order))):
        if claim.candidates:
            options, why = _adopted(pkg, claim, base, fetch=fetch)
            if options:
                ready.append((claim, options))
            elif ids:
                skipped.append({"id": claim.id, "reason": "no_commits", "landed": False, "message": why})
            continue
        ref = f"refs/remotes/{claim.branch}" if claim.remote else f"refs/heads/{claim.branch}"
        if not cl.ahead(pkg.root, ref, base):
            if ids:
                skipped.append({"id": claim.id, "reason": "no_commits", "message": f"{claim.branch} has no new commits"})
            continue
        item = _item_at(pkg, ref, claim.id)
        if item is None or item.status != "done":
            if ids:
                skipped.append({"id": claim.id, "reason": "not_done",
                                "message": f"{claim.id} isn't done on {claim.branch}: run its done there first"})
            continue
        ready.append((claim, [(ref, None)]))
    return ready, skipped


def _adopted(pkg: Package, claim: cl.Claim, base: str, *, fetch: bool) -> tuple[list[Option], str]:
    """An adopted claim's candidates that have commits to land (fetched first with `fetch`), and else why not."""
    options: list[Option] = []
    gone: list[str] = []
    for cand in claim.candidates:
        if fetch:
            try:
                if cl.fetch_candidate(pkg.root, cand) is None:
                    gone.append(cand.get("name") or cand["ref"])
                    continue
            except cl.GitError:
                pass  # the remote can't be reached: try what was fetched last
        if cl.ref_exists(pkg.root, cand["ref"]) and cl.ahead(pkg.root, cand["ref"], base):
            options.append((cand["ref"], cand))
    names = ", ".join(c.get("name") or c["ref"] for c in claim.candidates)
    why = f"{claim.id}'s adopted branches ({names}) have no new commits" + (f"; gone: {', '.join(gone)}" if gone else "")
    return options, why


def land(
    pkg: Package,
    ids: list[str] | None = None,
    *,
    verify: bool = True,
    fetch: bool = False,
    push: bool = False,
    release: bool = False,
    dry_run: bool = False,
    accept_base: bool = False,
    require_review: bool = False,
    on_check: Callable[[str, Check], None] | None = None,
) -> dict:
    """Land finished claim branches on the integration branch, one at a time, testing each merged result.
    `accept_base` trusts the commits on the integration branch that `its` didn't make (a person has looked).
    `require_review` lands only what has an approving review of exactly what would merge (as does the integration
    branch's `gate.require_review`); a changes_requested verdict on it always refuses (review.py)."""
    if not cl.in_git(pkg.root):
        raise WorkError("not_git", "landing needs a git repository")
    root = pkg.root
    base = integration_branch(pkg)
    if cl.current_branch(root) != base:
        raise WorkError("not_integration_branch", f"run its land on {base}, in the main checkout",
                        details={"branch": cl.current_branch(root), "integration_branch": base})
    if _git(root, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise WorkError("dirty", f"{base} has uncommitted changes; commit or stash them first")
    remote = remote_of(pkg)
    if fetch and remote:
        try:
            cl.fetch(root, remote, base)
        except cl.GitError as exc:
            raise WorkError("fetch_failed", str(exc)) from exc
        tracking = f"{remote}/{base}"
        if cl.ref_exists(root, tracking) and _git(root, "merge", "--ff-only", "--quiet", tracking).returncode != 0:
            raise WorkError("diverged", f"{base} and {tracking} have diverged; reconcile them first")
    trusted = check_base(pkg, base, remote, accept=accept_base, write=not dry_run)

    landed: list[dict] = []
    skipped: list[dict] = []
    policy = gate.Policy.of(gate.manifest_at(pkg, "HEAD") or {}, "HEAD")
    held_out = policy.acceptance  # kept out of the ledger
    store_remote = policy.acceptance_remote or remote
    if fetch and store_remote:  # the held-out store, which a clone doesn't have (heldout.py)
        heldout.fetch_store(root, store_remote)
    ready, early = _candidates(pkg, "HEAD", ids, fetch=fetch)
    skipped += early
    pending = list(ready)
    progress = True
    broken: dict | None = None  # the integration branch itself fails a check: no other item can land on it
    while pending and progress and broken is None:  # an item whose dependency lands later gets another turn
        progress = False
        for claim, options in list(pending):
            if broken is not None:
                break
            items = load_backlog(pkg)
            item = next((i for i in items if i.id == claim.id), None)
            waiting = blocked_by(item, items) if item else []
            if waiting:
                continue
            pending.remove((claim, options))
            progress = True
            chosen: dict | None = None
            tried: list[dict] = []  # an adopted claim's candidates that didn't land, in the order they were tried
            would: dict | None = None  # in a dry run, the first candidate that passes the gate
            for ref, cand in options:  # an adopted claim's candidates, in turn: the first that passes lands
                if would is not None:
                    tried.append({"id": claim.id, "branch": cand["name"] if cand else claim.branch,
                                  "reason": "not_tried", "landed": False,
                                  "message": f"tried only if {would['branch']} fails its checks"})
                    continue
                if chosen is not None:
                    tried.append({"id": claim.id, "branch": cand["name"] if cand else claim.branch,
                                  "reason": "not_chosen", "landed": False,
                                  "message": f"{claim.id} landed from {chosen['branch']}, which was tried first"})
                    continue
                outcome = _land_one(pkg, claim, ref, verify=verify, dry_run=dry_run, on_check=on_check,
                                    remote=remote, require_review=require_review, candidate=cand,
                                    strength=len(options) > 1)
                if not dry_run:
                    _record(pkg, claim, ref, cand, outcome, held_out)
                if outcome["landed"]:
                    chosen = outcome
                elif dry_run and outcome.get("reason") == "dry_run":
                    would = {**outcome, "branch": outcome.get("branch") or (cand["name"] if cand else claim.branch)}
                    tried.append(outcome)
                elif outcome.get("reason") == "base_failing":
                    broken = outcome
                    break
                else:
                    tried.append(outcome)
            if chosen is not None:  # the item landed: the candidates tried before it, and after, are its story
                landed.append(chosen)
                if tried:
                    chosen["tried"] = [_tried(claim.id, t) for t in tried]
            else:
                skipped += tried + ([broken] if broken is not None and broken["id"] == claim.id else [])
    for claim, _ in pending if broken is not None else []:
        skipped.append({"id": claim.id, "branch": claim.branch, "reason": "base_failing", "landed": False,
                        "message": f"not tried: {broken['message']}"})
    for claim, _ in pending if broken is None else []:
        items = load_backlog(pkg)
        item = next((i for i in items if i.id == claim.id), None)
        skipped.append({"id": claim.id, "branch": claim.branch, "reason": "waiting", "landed": False,
                        "blocked_by": blocked_by(item, items) if item else [],
                        "message": f"{claim.id} depends on items that aren't done on {base}"})

    pushed, push_error = False, None
    if push and remote and landed and not dry_run:
        proc = _git(root, "push", "--quiet", remote, f"refs/heads/{base}:refs/heads/{base}")
        if proc.returncode != 0:  # what landed stays landed here; the claims stay too, until a push holds it
            push_error = (f"landed {len(landed)} item(s) locally, but pushing {base} failed: {proc.stderr.strip()}; "
                          f"its land --push again, or git push {remote} {base}")
        else:
            pushed = True
    released: list[str] = []
    if release and not dry_run and not push_error:
        for outcome in landed:
            try:  # pushed claim branches go too, but only once the integration branch holds their work remotely
                cl.release_claim(root, outcome["id"], remote=pushed, base_ref=base, closed={outcome["id"]})
                released.append(outcome["id"])
            except cl.GitError as exc:
                outcome["release_error"] = str(exc)
    return {
        "schema": SCHEMA, "ok": True, "base": base, "dry_run": dry_run, "landed": landed, "skipped": skipped,
        "released": released, "pushed": pushed, "push_error": push_error, "base_trust": trusted,
        "proposals": [shown(pkg, pkg.rel(p)) for p, _ in load_proposals(pkg)],
    }


def _record(pkg: Package, claim: cl.Claim, ref: str, cand: dict | None, outcome: dict, held_out: str) -> None:
    """The ledger record of one try at landing: what `its status` shows as the last land, and what `its brief
    --retry` reads back. `base` is the integration branch the merge was checked on."""
    root = pkg.root
    reason = "landed" if outcome["landed"] else outcome.get("reason", "skipped")
    failed = reason in ledger.FAILURES
    why = outcome.get("findings") or ([{"message": outcome["message"]}] if outcome.get("message") else [])
    ledger.record(pkg, claim.id, "land", reason,
                  findings=sorted({f["kind"] for f in outcome.get("findings", [])}) or None,
                  checks=[c["name"] for c in outcome.get("checks", []) if not c["passed"]] or None,
                  branch=cand["name"] if cand else claim.branch, adopted=bool(cand),
                  agent=cand.get("agent") if cand else None,
                  head=gitx.out(root, "rev-parse", "--verify", "--quiet", ref, check=False).strip() or None,
                  base=gitx.out(root, "rev-parse", "--verify", "--quiet",  # a landed merge's first parent: the tip
                                f"{outcome['commit']}^1" if outcome.get("landed") and outcome.get("commit") else "HEAD",
                                check=False).strip() or None,
                  attempt=len(ledger.failures(pkg, claim.id)) + 1 if failed else None,
                  collateral=True if reason == "base_failing" else None,
                  **(ledger.failure_fields(outcome.get("checks"), why, acceptance=held_out) if failed else {}))


def _tried(ident: str, outcome: dict) -> dict:
    """A candidate that didn't land, as the landed item's entry lists it."""
    message = str(outcome.get("message") or outcome.get("reason"))
    return {"branch": outcome.get("branch"), "reason": outcome.get("reason"),
            "message": message.removesuffix(f"; {ident} was not landed"),
            "failing_checks": [c["name"] for c in outcome.get("checks", []) if not c["passed"]] or None,
            "held_out_failed": outcome.get("held_out_failed") or None}


def check_base(pkg: Package, base: str, remote: str | None, *, accept: bool = False, write: bool = True) -> str:
    """Refuse (`repo_config_changed`) while the repository's git config names programs or remotes `its` hasn't
    recorded, and (`base_untrusted`) while the integration branch holds commits `its` doesn't trust, unless `accept`.
    Returns how it is trusted: "trusted", "first_use" (nothing was recorded yet) or "accepted". Without `write`
    (a dry run) nothing is recorded."""
    root = pkg.root
    changed = trust.config_changes(root)
    if changed and not accept:
        raise WorkError(
            "repo_config_changed",
            f"the repository's git config names programs or remotes that its hasn't seen ({', '.join(changed[:5])}"
            f"{', ...' if len(changed) > 5 else ''}). An agent's worktree can write this config, and git runs those "
            "programs on its own when land checks a merge out or pushes; look at them (git config --list "
            "--show-scope), then run its land --accept-base if they are yours", EXIT_NOT_LANDED, {"keys": changed})
    if write:
        trust.record_config(root)
    asked: dict = {}
    try:
        left = trust.untrusted(root, base, "HEAD", remote, asked)
    except gitx.GitError as exc:
        raise WorkError("git_error", f"couldn't read {base}'s history: {exc}") from exc
    except trust.RecordUnreadable as exc:
        if accept and write and trust.record(root, base, "HEAD"):
            return "accepted"
        raise WorkError(
            "trust_record_unreadable",
            f"its can't tell which of {base}'s commits it trusts: {exc}. Code a land ran, or an agent, can do this to "
            f"let a moved {base} through as if nothing were recorded; look at {base} (git log {base}), make sure the "
            "record is a file its can write, then run its land --accept-base", EXIT_NOT_LANDED,
            {"integration_branch": base}) from exc
    if left is None or (left and accept):
        if write:
            trust.record(root, base, "HEAD")
        return "first_use" if left is None else "accepted"
    if not left:
        return "trusted"
    where = f"on {remote}'s {base} " if remote else ""
    unreached = f"; {remote} couldn't be reached to ask" if remote and "remote" in asked and not asked["remote"] else ""
    raise WorkError(
        "base_untrusted",
        f"{base} has {len(left)} commit(s) that its didn't make and that aren't {where or 'pushed '}"
        f"({left[0]}{', ...' if len(left) > 1 else ''}{unreached}). An agent's worktree can move {base}, and its "
        f"local copy of the remote's, and {base} holds the gate's rules; look at them (git log {base}), then run its "
        "land --accept-base if they are yours", EXIT_NOT_LANDED, {"integration_branch": base, "commits": left})


def _moved(root: Path, base: str, before: str, remote: str | None) -> bool:
    """Whether the integration branch holds commits `its` doesn't trust, or the record can't say."""
    try:
        return bool(trust.untrusted(root, base, before, remote))
    except trust.RecordUnreadable:
        return True


def _land_one(pkg: Package, claim: cl.Claim, ref: str, *, verify: bool, dry_run: bool,
              on_check: Callable[[str, Check], None] | None, remote: str | None = None,
              require_review: bool = False, candidate: dict | None = None, strength: bool = False) -> dict:
    """Merge one claim in a throwaway worktree, check the merged result there, and only then fast-forward the
    integration branch to it. The user's checkout is never merged into, reset or cleaned, so nothing in it (untracked
    notes included) can be lost, and a status written there while the checks run survives.

    Red on parent runs for every branch: a claim branch's `Status: done` says `its done` ran, but the branch's
    own commits wrote it, so it vouches for nothing. `candidate` is an adopted claim's vendor branch (`ref`): nobody
    ran `its done` on it at all, so land also counts the item's own held-out tests in and sets the item done in the
    merge commit. `strength` runs the test-strength check on it whatever `gate.mutation` says: the item has several
    candidates, and the first to pass is chosen by its test results (mutation.py)."""
    root = pkg.root
    result = {"id": claim.id, "branch": candidate["name"] if candidate else claim.branch, "landed": False}
    if candidate:
        result.update(adopted=True, claim_branch=claim.branch)
    setup = {} if candidate else cl.setup_of(root, claim.id)
    try:  # the done gate again, on what would merge
        inspection = gate.inspect(pkg, claim.id, "HEAD", head=ref, setup_files=setup)
    except gate.GateError as exc:
        return {**result, "reason": "gate_error", "message": f"{claim.id} can't be checked: {exc}"}
    refused = pipeline.refusal(inspection)
    if refused:
        return {**result, "reason": refused["reason"], "findings": refused["findings"], "message": refused["message"]}
    refused = reviews.land_refusal(pkg, claim.id, inspection, require=require_review or reviews.needs_review(inspection))
    if refused:
        return {**result, **refused}
    review = reviews.standing(pkg, claim.id, inspection)
    approved = review if review and review["current"] and review["passed"] else None
    conflicts = cl.conflicting_files(root, "HEAD", ref)
    generated = pipeline.generated_files(pkg)
    real = [f for f in conflicts or [] if f not in generated]
    if real:
        return {**result, "reason": "conflict", "files": real,
                "message": f"{claim.branch} conflicts with the integration branch in {', '.join(real)}; "
                           "merge the integration branch into it and resolve them there"}
    if dry_run:
        return {**result, "reason": "dry_run", "message": "would land"}
    before = _git(root, "rev-parse", "HEAD").stdout.strip()
    if _moved(root, integration_branch(pkg), before, remote):  # moved since land checked it
        return {**result, "reason": "base_untrusted",
                "message": f"{integration_branch(pkg)} moved to a commit its didn't make while landing; run its land "
                           "again to see it"}
    item_title = (inspection.planned or _item_at(pkg, ref, claim.id) or BacklogItem(claim.id, "", 3, 0, 0)).title
    message = f"Land {claim.id}: {item_title}".rstrip(": ")
    trailers = [f"Adopted: {candidate['name']}"] if candidate else []
    if approved:  # a trailer, so the history says what review the landed content had
        trailers.append(f"Reviewed: approved {approved['at'][:10]} ({approved['digest']})")
    if trailers:
        message += "\n\n" + "\n".join(trailers)
    try:
        with pipeline.scratch(root, before, "land") as (tree, here):
            checked = _check_merge(pkg, claim, ref, inspection, tree, here, before, message, generated, verify=verify,
                                   candidate=candidate, on_check=on_check, strength=strength)
    except gitx.GitError as exc:
        return {**result, "reason": "git_error", "message": f"couldn't check the merge in a worktree: {exc}"}
    if "reason" in checked:
        return {**result, **checked}
    commit, checks = checked["commit"], checked["checks"]
    with holding_lock(pkg):
        if _git(root, "rev-parse", "HEAD").stdout.strip() != before:
            return {**result, "reason": "base_moved", "checks": checks,
                    "message": "the integration branch moved while the checks ran; run its land again"}
        ff = _git(root, "merge", "--ff-only", "--quiet", commit)
        if ff.returncode != 0:
            return {**result, "reason": "checkout_blocked", "checks": checks,
                    "message": "the merged result passed, but your checkout couldn't be moved to it: "
                               f"{ff.stderr.strip() or ff.stdout.strip()}"}
        recorded = trust.record(root, integration_branch(pkg), commit)
    refresh_mirror(pkg)
    warnings = list(inspection.warnings)
    if not recorded:
        warnings.append({"kind": "trust_not_recorded",
                         "message": f"{claim.id} landed, but its couldn't record the new tip as trusted (the state "
                                    "folder can't be written); the next land will refuse until a person runs its land "
                                    "--accept-base"})
    return {**result, "landed": True, "commit": commit, "checks": checks, "warnings": warnings,
            "held_out": checked["held_out"], "reverified": checked["reverified"], "review": approved,
            "red_on_parent": checked["red_on_parent"], "strength": checked.get("strength"),
            **({"timing": checked["timing"]} if checked.get("timing") else {}),
            "checks_skipped": None if (verify and pkg.repo_layout) else
            ("--no-verify" if not verify else "this is a planning package, not a scaffolded repo")}


def _check_merge(pkg: Package, claim: cl.Claim, ref: str, inspection: gate.Inspection, tree: Path, here: Path,
                 before: str, message: str, generated: set[str], *, verify: bool, candidate: dict | None,
                 on_check: Callable[[str, Check], None] | None, strength: bool = False) -> dict:
    """In the throwaway worktree `tree` at `before`: merge `ref`, run the done gate's checks on the merged result
    (the shared pipeline, as `its gate` runs them), check again the done items the merge touched, and write the
    Verified marks into the merge commit. Returns why not (`reason`), or the commit to fast-forward to."""
    prefix = gitx.out(pkg.root, "rev-parse", "--show-prefix", check=False).strip()
    merged = pipeline.merge_into(tree, prefix, ref, message, generated)
    if merged:
        return merged
    out: dict = {"checks": [], "held_out": None, "reverified": [], "red_on_parent": None}
    if verify and pkg.repo_layout:
        item = inspection.planned or _item_at(pkg, ref, claim.id)
        if item is None:
            return {"reason": "not_found", "message": f"{claim.id} isn't in the backlog, so it has no checks to run"}
        policy = inspection.policy
        folder = prefix + policy.acceptance
        done_there = heldout.done_ids(load_backlog(Package.load(here)))
        if candidate:  # landing sets the item done, so its own held-out tests count
            done_there = set(done_there) | {claim.id}
        outcome = pipeline.run_checks(pkg, claim.id, inspection, item, here, tree=tree, acceptance=True,
                                      done=done_there, strength=strength,
                                      on_check=(lambda c: on_check(claim.id, c)) if on_check else None,
                                      then=lambda runner: _reverify(pkg, claim.id, runner, here, before, policy.run,
                                                                    on_check))
        checks = outcome["checks"]
        out.update(held_out=outcome.get("held_out"), red_on_parent=outcome.get("red_on_parent"),
                   strength=outcome.get("strength"), timing=outcome.get("timing"))
        if outcome["reason"] == "git_error":
            return {"reason": "git_error", "message": outcome["message"]}
        if outcome["reason"] == "check_failed" and checks and checks[-1]["name"] == "setup":
            return {"reason": "check_failed", "checks": checks,
                    "message": f"{outcome['message']} in the merge worktree; {claim.id} was not landed"}
        if outcome["reason"] == "check_failed":
            failed = checks[-1]
            return _failed(pkg, claim, {}, checks, Check(failed["name"], failed["command"]), tree, here, before,
                           folder, policy, out["held_out"])
        if outcome["reason"] is not None:
            return {"reason": outcome["reason"], "findings": outcome["findings"], "checks": checks,
                    "red_on_parent": out["red_on_parent"], "message": f"{outcome['message']}; {claim.id} was not landed"}
        others = outcome["then"]
        if "reason" in others:
            return {**others, "checks": checks + others.pop("checks", [])}
        out.update(checks=checks + others["checks"], reverified=others["reverified"])
        _mark_landed(here, tree, claim.id, before, out["reverified"], set_done=bool(candidate))
    elif candidate:  # no checks ran (--no-verify, or a planning package), but the item still becomes done
        _mark_landed(here, tree, claim.id, before, [], set_done=True, skipped=not verify)
    out["commit"] = _git(tree, "rev-parse", "HEAD").stdout.strip()
    return out


BASE_CHECKED = ("test", "lint", "acceptance")  # Verify is the item's own: it is meant to fail without the item


def _failed(pkg: Package, claim: cl.Claim, result: dict, checks: list[dict], check: Check, tree: Path, here: Path,
            before: str, folder: str, policy: gate.Policy, held: dict | None) -> dict:
    """Why a check failed on the merged result, and whose fault it is. A test, lint or held-out check that fails on
    the integration branch too, before the item is merged, is the integration branch's (`base_failing`), not the
    item's (B14). A held-out failure is named by the item whose held-out tests failed."""
    failed = checks[-1]
    name = check.name
    if name in BASE_CHECKED and not failed.get("time_limit"):  # stopped by the run's limit: no time for more
        on_base = _on_base(tree, here, before, check, folder, policy, lead=pkg.root)
        if on_base is not None and not on_base["passed"]:
            base = integration_branch(pkg)
            return {**result, "reason": "base_failing", "checks": checks, "base_check": on_base,
                    "message": f"{name} fails on {base} itself, before {claim.id} is merged ({check.command}); fix "
                               f"{base}, then run its land again"}
    owners = heldout.failing_items(failed, folder)
    if owners:
        whose = ", ".join(f"{o}'s held-out tests ({folder.rstrip('/')}/{o}/)" for o in owners)
        message = f"{name} failed on the merged result: {whose}; {claim.id} was not landed"
    else:
        message = f"{name} failed on the merged result; {claim.id} was not landed"
    return {**result, "reason": "check_failed", "checks": checks, "held_out": held, "held_out_failed": owners,
            "message": message}


def _on_base(tree: Path, here: Path, before: str, check: Check, folder: str, policy: gate.Policy,
             lead: Path | None = None) -> dict | None:
    """Run `check` on the integration branch as it was before the merge, in the same worktree: held-out tests of
    the items done there (the folder's and the store's), after setup. None when it can't tell: the worktree can't be
    moved there, or setup fails there (one failed install must not read as "main itself fails" and skip every other
    claim in the run)."""
    if _git(tree, "checkout", "--detach", "--quiet", "--force", before).returncode != 0:
        return None
    box = Path(tempfile.mkdtemp(prefix="its-held-out-")) if (
        check.name == "acceptance" and policy.acceptance_run in heldout.OUTSIDE) else None
    try:
        try:
            view = heldout.view(tree, folder, heldout.done_ids(load_backlog(Package.load(here))), black_box=box)
        except (gitx.GitError, OSError):
            return None
        if check.name == "acceptance" and (view is None or not view["runs"]):
            return {"name": check.name, "command": check.command, "passed": True, "exit_code": 0, "output": "",
                    "skipped": "no held-out test of an item done there"}
        with judge.for_tree(tree, here, policy.check_tree, [folder], lead=lead, sandbox_mode=policy.sandbox,
                            network=policy.sandbox_network) as runner, \
                pipeline.started_services(Package.load(here), policy, here, tree, True) as started:
            if isinstance(started, dict):  # no containers, so nothing shows whether the check fails there
                return None
            runner.box = box
            if policy.commands.get("setup"):
                setup = runner.setup(policy.commands["setup"], policy.run)
                if not setup["passed"]:  # can't tell whether the check fails there: a flaky install isn't main's fault
                    return None
            migrate = pipeline.migrate_check(policy, started)
            # A database with no schema there shows nothing about whether the check itself fails.
            if migrate is not None and not runner.run(migrate, policy.run)["passed"]:
                return None
            return runner.run(check, policy.run, black_box=box,
                              oracle=pipeline.oracle_entry(policy) if box is not None else None,
                              app=pipeline.app_for(policy, check))
    except gitx.GitError:
        return None
    finally:
        if box is not None:
            shutil.rmtree(box, ignore_errors=True)


def _reverify(pkg: Package, ident: str, runner: judge.CheckRunner, here: Path, before: str, settings,
              on_check: Callable[[str, Check], None] | None) -> dict:
    """Run again the Verify command of every other done item whose Touches the merge changed, so its Verified mark
    can be refreshed in the merge commit and `its drift` stays quiet for what land has checked. One that fails
    refuses the landing: the merge broke an item that was done. They run in `runner`'s tree, where the item's own
    checks ran; `here` is the merge worktree's package folder."""
    merged = Package.load(here)
    changed = [f for f in _git(here, "diff", "-z", "--name-only", "--relative", before, "HEAD").stdout.split("\0") if f]
    checks: list[dict] = []
    again: list[str] = []
    for other in load_backlog(merged):
        if other.id == ident or other.status != "done" or not other.touches or not other.verify_command:
            continue
        if (other.get("Verified") or "").startswith("skipped") or not any(covered(f, other.touches) for f in changed):
            continue
        check = Check(f"verify {other.id}", other.verify_command)
        if on_check:
            on_check(ident, check)
        runner.lock()
        try:
            checks.append(runner.run(check, settings))
        finally:
            runner.unlock()
        if not checks[-1]["passed"]:
            return {"reason": "check_failed", "checks": checks,
                    "message": f"{other.id}'s Verify fails on the merged result ({other.verify_command}), so merging "
                               f"{ident} broke work that was done; {ident} was not landed"}
        again.append(other.id)
    return {"checks": checks, "reverified": again}


def _mark_landed(here: Path, tree: Path, ident: str, before: str, others: list[str], *, set_done: bool = False,
                 skipped: bool = False) -> None:
    """Write the Verified mark of the landed item, and of the other items checked again, from the merged tree, and
    amend the merge commit with it: the mark then describes what landed, not the agent's working tree (E1).
    `set_done` also sets the landed item done (an adopted branch, where nobody ran `its done`); `skipped` marks it
    unchecked, as `--no-verify` does."""
    merged = Package.load(here)
    stamp = f"{date.today().isoformat()}, base {before[:10]}"
    wrote = False
    for item in load_backlog(merged):
        if item.id != ident and item.id not in others:
            continue
        if set_done and item.id == ident and item.status != "done":
            set_field(merged, item.id, "Status", "done")
        if skipped and item.id == ident:
            set_field(merged, item.id, "Verified", SKIPPED_MARK, add=True)
            wrote = True
            continue
        tree_hash = touches_hash_at(merged, item.touches, "HEAD")
        set_field(merged, item.id, "Verified", stamp + (f", tree {tree_hash}" if tree_hash else ""), add=True)
        wrote = True
    if wrote:
        _git(tree, "add", "--", str(merged.path_of(BACKLOG)))
        _git(tree, "commit", "--quiet", "--amend", "--no-edit")
