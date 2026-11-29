"""The run ledger: one JSON line per attempt at an item, so `its stats` can say what works.

`start`, `adopt`, `done`, `block`, `land`, `gate`, `review --reply` and the Stop hook each append a record to
`runs/<ID>.jsonl` in the repository's state folder, outside the repository (`locking.state_dir`). That is on the
lead's machine, shared by every worktree, never committed and never part of a diff, so writing it can't trip the done
gate or conflict at land. An agent whose sandbox can't write there records nothing; the lead's
`&& its done --result` and `its land` still do.

A record is `{ts, item, event, outcome, ...}`. `done` records the checks and the gate's findings; with `--result`
it adds what the agent reported (`agent`, `cost_usd`, `turns`, `duration_ms`, `session_id`). A failed attempt
(`done`, `land` or `gate`) also records its number (`attempt`), the failing checks and tests and the findings'
messages: `its brief --retry` reads the last one back, and that is the only way anything here reaches an agent's
prompt. A failure that isn't the change's (`base_failing`: the integration branch fails on its own) is marked
`collateral`, and doesn't count as an attempt. Otherwise the ledger is for people deciding how to size and assign work.

Each `start` (and the `adopt` that claims an item) begins a run with a new `run` ID, which every later record for
the item carries until the next one: one ID links the start, the agent's result, `done`, the review and `land`.
`its stats` gives each rate with a 95% Wilson interval, and calls groups comparable only from `COMPARABLE` items
each: below that, the intervals overlap too much to rank agents or sizes, or to recalibrate anything.
"""
from __future__ import annotations

import json
import math
import re
import statistics
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import gitx
from .locking import state_dir
from .package import Package

EVENTS = ("start", "adopt", "brief", "done", "block", "land", "gate", "hook", "review")
FAILURES = ("check_failed", "gate_error", "no_fork_point", "test_changes", "dependency_changes", "outside_touches",
            "no_changes")  # the outcomes of `done`, `land` and `gate` that end an attempt at the item
KEPT_TESTS = 20
KEPT_MESSAGES = 10
KEPT_ERROR_LINES = 5  # lines of a check's output, when it wrote no test report: the first that look like errors
# (`path:12:5: F401 ...`, `error: ...`, `ValueError: ...`), else the last lines. A linter's summary comes last, so
# the tail alone was the summary, not the errors (round 6 B6).
ERROR_LINE_RE = re.compile(r":\d+(:\d+)?:?\s|\berror\b|\w(Error|Exception):|^E\s|\bFAIL(ED)?\b", re.IGNORECASE)
COMPARABLE = 20  # items a group needs before its rate is compared with another's


def runs_dir(pkg: Package) -> Path | None:
    store = state_dir(pkg.root)
    return store / "runs" if store is not None else None


def new_run(pkg: Package, item: str) -> str | None:
    """Begin a run of `item` (at `start`, or the `adopt` that claims it): later records carry its ID."""
    folder = runs_dir(pkg)
    if folder is None:
        return None
    run = uuid.uuid4().hex[:12]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{item}.run").write_text(run + "\n", encoding="utf-8")
    except OSError:
        return None
    return run


def run_of(pkg: Package, item: str) -> str | None:
    """The ID of the item's current run, or None."""
    folder = runs_dir(pkg)
    if folder is None:
        return None
    try:
        return (folder / f"{item}.run").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def record(pkg: Package, item: str, event: str, outcome: str, **fields) -> None:
    """Append one record, with the item's current run ID. A ledger that can't be written never stops the command
    that is recording."""
    folder = runs_dir(pkg)
    if folder is None:
        return
    fields.setdefault("run", run_of(pkg, item))
    entry = {"ts": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "item": item, "event": event,
             "outcome": outcome, **{k: v for k, v in fields.items() if v is not None}}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{item}.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass


def failure_fields(checks: list[dict] | None, findings: list[dict] | None, *, acceptance: str | None = None) -> dict:
    """What a failed attempt records for `its brief --retry`: the failing checks, the failing tests their test
    reports name, the findings' messages, and the first error lines (`errors`): why each failing test failed, from
    the test report, or the first error lines of a check's output when it wrote none (B12: `ENOENT: no such file` says what
    "verify failed" doesn't). Nothing from the held-out tests in `acceptance` (the folder) goes in `errors`: their
    messages hold the expected values."""
    failing = [c for c in checks or [] if not c.get("passed")]
    tests = sorted({t for c in failing for t in (c.get("results") or {}).get("failed_tests") or []})
    return {"failing_checks": [c["name"] for c in failing] or None, "failing_tests": tests[:KEPT_TESTS] or None,
            "messages": [str(f.get("message")) for f in findings or []][:KEPT_MESSAGES] or None,
            "errors": error_lines(failing, acceptance) or None}


def error_lines(failing: list[dict], acceptance: str | None) -> list[str]:
    """A few lines that say why the failing checks failed, none of them from a held-out test."""
    folder = "/" + acceptance.strip("/") + "/" if acceptance else None
    out: list[str] = []
    for check in failing:
        if check.get("name") == "acceptance":
            continue
        results = check.get("results") or {}
        if results.get("report"):
            for m in results.get("failure_messages") or []:
                if not folder or folder not in "/" + str(m.get("test", "")).split("::", 1)[0]:
                    out.append(f"{check['name']}: {m.get('test')}: {m.get('message')}")
            continue
        output = str(check.get("output") or "")
        if folder and folder.strip("/") in output:  # it ran held-out tests, and can't be told apart from them
            continue
        lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
        picked = [ln for ln in lines if ERROR_LINE_RE.search(ln)][:KEPT_ERROR_LINES] or lines[-KEPT_ERROR_LINES:]
        out += [f"{check['name']}: {ln[:200]}" for ln in picked]
    return out[:KEPT_MESSAGES]


def of(pkg: Package, item: str, folder: Path | None = None) -> list[dict]:
    """One item's records, oldest first. `folder` is `runs_dir(pkg)`, for a caller reading many items."""
    folder = folder or runs_dir(pkg)
    path = folder / f"{item}.jsonl" if folder is not None else None
    if path is None or not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            out.append(entry)
    return out


def is_failure(entry: dict) -> bool:
    """Whether a record ends a failed attempt at its item: a refusal or failed check from `done` (not `--check`),
    `land` or `gate`, unless it was the integration branch's own failure."""
    return (entry.get("event") in ("done", "land", "gate") and entry.get("outcome") in FAILURES
            and not entry.get("check_only") and not entry.get("collateral"))


def failures(pkg: Package, item: str) -> list[dict]:
    """The failed attempts in the item's current run (since it was started or adopted), oldest first. One attempt is one agent
    run (its `session_id`, from `done --result`) or one commit (`head`): running `its done` again on the same work,
    or gating the same commit twice, is the same attempt, and only its latest record is kept."""
    entries = of(pkg, item)
    current = run_of(pkg, item)
    if current:
        scope = [e for e in entries if e.get("run") == current]
    else:  # a ledger from before run IDs: everything since the last start
        last = max((n for n, e in enumerate(entries) if e.get("event") == "start"
                    or (e.get("event") == "adopt" and e.get("outcome") == "claimed")), default=-1)
        scope = entries[last + 1:]
    seen: dict[str, dict] = {}
    for e in scope:
        if is_failure(e):
            key = str(e.get("session_id") or e.get("head") or e.get("ts"))
            seen.pop(key, None)
            seen[key] = e
    return list(seen.values())


def carry_gate_failures(pkg: Package, item: str, entries: list[dict], tip: str, run: str) -> None:
    """The lead's `its gate` of a vendor branch before `its adopt` claimed it is that agent's first attempt: copy
    its failures of `tip` (gated outside any run, or in a run that is over) into the run the adoption started, so
    `its brief --retry` has them (round 6 B5: the README's own order, gate then adopt, lost them)."""
    since = max((n for n, e in enumerate(entries) if e.get("event") == "land" and e.get("outcome") == "landed"),
                default=-1)
    for e in entries[since + 1:]:
        if e.get("event") == "gate" and e.get("head") == tip and e.get("run") != run and is_failure(e):
            record(pkg, item, "gate", e["outcome"], **{k: v for k, v in e.items()
                                                       if k not in ("ts", "item", "event", "outcome", "run")},
                   run=run, carried=e.get("ts"))


def read(pkg: Package) -> list[dict]:
    folder = runs_dir(pkg)
    if folder is None or not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("item"):
                out.append(entry)
    return sorted(out, key=lambda e: e.get("ts", ""))


def _bucket(n: int | None) -> str:
    if n is None:
        return "unknown"
    return "1 file" if n <= 1 else "2-3 files" if n <= 3 else "4+ files"


def wilson(successes: int, n: int, z: float = 1.96) -> list[float] | None:
    """The 95% Wilson score interval of a rate of `successes` in `n`, as [low, high], or None for n = 0."""
    if n <= 0:
        return None
    p = successes / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    scale = 1 + z * z / n
    return [round(max(0.0, (centre - margin) / scale), 2), round(min(1.0, (centre + margin) / scale), 2)]


def _attempt(e: dict) -> bool | None:
    """Whether a record is an attempt that passed (True) or failed (False), or None when it isn't an attempt: `done`
    (not `--check`), or `land` of an adopted candidate, which nobody ran `its done` on."""
    event, outcome = e.get("event"), e.get("outcome")
    if event == "done" and not e.get("check_only"):
        return outcome == "passed"
    adopted = e.get("adopted", bool(e.get("branch")))  # older records named the branch for candidates only
    if event == "land" and adopted and (outcome == "landed" or outcome in FAILURES) and not e.get("collateral"):
        return outcome == "landed"
    return None


def _p90(values: list[float]) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 4)
    return round(statistics.quantiles(values, n=10, method="inclusive")[-1], 4)


def _begins(e: dict) -> bool:
    """Whether a record begins a run: `start`, or the `adopt` that claims the item."""
    return e.get("event") == "start" or (e.get("event") == "adopt" and e.get("outcome") == "claimed")


def _hours(since: str | None, until: str | None) -> float | None:
    """Hours from one record's time to another's, or None when either is missing (or the order is wrong)."""
    try:
        a, b = datetime.fromisoformat(str(since)), datetime.fromisoformat(str(until))
    except ValueError:
        return None
    if since is None or until is None or b < a:
        return None
    return round((b - a).total_seconds() / 3600, 2)


def _flow(records: list[dict]) -> dict:
    """How the item's work flowed, from the run that landed last: `lead_time_h` from its start (or adopt) to land,
    `wait_h` from when the lead had it to land (the last done on the branch; for an adopted item, the adopt of the
    candidate that landed), and `review_wait_h` from then to its first review. `reopened`: started again after it landed."""
    out = {"lead_time_h": None, "wait_h": None, "review_wait_h": None, "reopened": False}
    lands = [e for e in records if e.get("event") == "land" and e.get("outcome") == "landed"]
    if not lands:
        return out
    landed = lands[-1]
    out["reopened"] = any(_begins(e) and e.get("ts", "") > lands[0].get("ts", "") for e in records)
    run = landed.get("run")
    upto = [e for e in records if e.get("ts", "") <= landed.get("ts", "")]
    scope = [e for e in upto if e.get("run") == run] if run else upto
    start = next((e["ts"] for e in scope if _begins(e)), None)
    if landed.get("adopted"):
        ready = next((e["ts"] for e in scope if e.get("event") == "adopt" and e.get("branch") == landed.get("branch")),
                     None)
    else:
        ready = next((e["ts"] for e in reversed(scope) if e.get("event") == "done" and e.get("outcome") == "passed"
                      and not e.get("check_only")), None)  # the last: rework after a failed land is the agent's
    review = next((e["ts"] for e in scope if e.get("event") == "review" and ready and e["ts"] >= ready), None)
    out.update(lead_time_h=_hours(start, landed["ts"]), wait_h=_hours(ready, landed["ts"]),
               review_wait_h=_hours(ready, review))
    return out


REVERT_RE = re.compile(r'^((?:Revert "?)+).*?\b(T-\d+\.\d+)\b')


def reverted_items(pkg: Package, base: str | None) -> set[str]:
    """The items whose work a commit on `base` reverts: a subject like `Revert "Land T-1.2: ..."` (what `git revert`
    writes for land's merge). A revert of that revert puts the item back."""
    if base is None:
        return set()
    proc = gitx.run(pkg.root, "log", "--format=%s", "--grep=^Revert", base)
    out: dict[str, bool] = {}
    for subject in reversed(proc.stdout.splitlines() if proc.returncode == 0 else []):  # oldest first
        m = REVERT_RE.match(subject)
        if m:
            out[m.group(2)] = m.group(1).count("Revert") % 2 == 1
    return {ident for ident, gone in out.items() if gone}


def _summary(values: list[float]) -> dict | None:
    """The median and p90 of some hours, with how many items they come from."""
    if not values:
        return None
    return {"items": len(values), "median": round(statistics.median(values), 2), "p90": _p90(values)}


def stats(pkg: Package, reverted: set[str] | frozenset[str] = frozenset()) -> dict:
    """What the ledger says: per item and overall, how often `done` passed first time, what the gate refused, how
    land went, and what it cost, grouped by size (Touches entries) and by agent; and how the work flowed (`flow`):
    lead time, the wait for the lead and for a review, and landed items reopened or reverted (`reverted`, the IDs
    whose land a commit on the integration branch reverts).

    An adopted item's candidates are each an attempt by their own agent: `by_agent` counts each candidate agent's
    first attempt at the item, and the item's agent is the one whose candidate landed."""
    entries = read(pkg)
    items: dict[str, dict] = {}
    refusals: Counter = Counter()
    land: Counter = Counter()
    reviewed: Counter = Counter()
    by_size: dict[str, Counter] = defaultdict(Counter)
    by_agent: dict[str, Counter] = defaultdict(Counter)
    costs: list[float] = []
    records: dict[str, list[dict]] = {}
    candidates: dict[str, dict[str, tuple[str | None, bool]]] = {}  # item -> candidate agent -> its first attempt
    for e in entries:
        it = items.setdefault(e["item"], {"id": e["item"], "attempts": 0, "passed": 0, "failed": 0, "blocked": 0,
                                         "landed": False, "cost_usd": 0.0, "first_try": None, "touches": None,
                                         "agents": [], "agent": None, "started_by": None, "runs": [],
                                         "review": None, "candidates_tried": 0, "landed_by": None})
        records.setdefault(e["item"], []).append(e)
        if e.get("touches") is not None:
            it["touches"] = e["touches"]
        if e.get("run") and e["run"] not in it["runs"]:
            it["runs"].append(e["run"])
        agent = e.get("agent")
        if agent and agent not in it["agents"]:
            it["agents"].append(agent)
        event, outcome = e.get("event"), e.get("outcome")
        if agent and event in ("start", "adopt") and it["started_by"] is None:
            it["started_by"] = agent
        if isinstance(e.get("cost_usd"), (int, float)):
            it["cost_usd"] = round(it["cost_usd"] + float(e["cost_usd"]), 4)
            costs.append(float(e["cost_usd"]))
        passed = _attempt(e)
        if passed is not None and event == "land":  # an adopted candidate: each is its own agent's attempt
            name = agent or e.get("branch") or "unknown"
            tried = candidates.setdefault(e["item"], {})
            if name not in tried:
                tried[name] = (agent, passed)
                it["candidates_tried"] = len(tried)
        if passed is not None:
            it["attempts"] += 1
            it["passed" if passed else "failed"] += 1
            if it["first_try"] is None:
                it["first_try"] = passed
                it["agent"] = agent  # the agent that made the first attempt is the item's agent
            for kind in e.get("findings", []) if not passed else []:
                refusals[kind] += 1
            if outcome == "check_failed":
                refusals["check_failed"] += 1
        if event == "land" and passed is None and outcome in FAILURES and not e.get("collateral"):
            # a claim branch that passed done and then failed land: that attempt failed (round 6 S2)
            if it["passed"]:
                it["passed"] -= 1
                it["failed"] += 1
                if it["first_try"] and it["passed"] == 0 and it["failed"] == 1:
                    it["first_try"] = False
                for kind in e.get("findings", []):
                    refusals[kind] += 1
                if outcome == "check_failed":
                    refusals["check_failed"] += 1
        if event == "block":
            it["blocked"] += 1
        elif event == "review":
            reviewed[outcome] += 1
            it["review"] = outcome
        elif event == "land":
            land[outcome] += 1
            if outcome == "landed":
                it["landed"] = True
                if e.get("adopted") and agent:
                    it["landed_by"] = agent
    flows: dict[str, list[float]] = defaultdict(list)
    for it in items.values():
        # one identity per item: the agent that did the work (from its result or the vendor's branch), else whoever
        # started it, so a person's --agent at start and the model's name in its result aren't counted twice
        it["agent"] = it["landed_by"] or it["agent"] or it["started_by"] or (it["agents"][0] if it["agents"] else None)
        it.update(_flow(records[it["id"]]))
        it["reverted"] = it["id"] in reverted
        for key in ("lead_time_h", "wait_h", "review_wait_h"):
            if it[key] is not None:
                flows[key].append(it[key])
        if it["first_try"] is None:
            continue
        size = _bucket(it["touches"])
        by_size[size]["items"] += 1
        by_size[size]["first_try"] += bool(it["first_try"])
        tried = candidates.get(it["id"])
        for who, first in (tried.values() if tried else [(it["agent"], it["first_try"])]):
            by_agent[who or "unknown"]["items"] += 1
            by_agent[who or "unknown"]["first_try"] += bool(first)

    def rates(groups: dict[str, Counter]) -> dict:
        return {k: {"items": v["items"], "first_try": v["first_try"],
                    "first_try_rate": round(v["first_try"] / v["items"], 2) if v["items"] else None,
                    "interval": wilson(v["first_try"], v["items"]), "comparable": v["items"] >= COMPARABLE}
                for k, v in sorted(groups.items())}

    tried = [i for i in items.values() if i["first_try"] is not None]
    passed_first = sum(1 for i in tried if i["first_try"])
    return {
        "items": sorted(items.values(), key=lambda i: i["id"]),
        "records": len(entries),
        "attempted": len(tried),
        "first_try": passed_first,
        "first_try_rate": round(passed_first / len(tried), 2) if tried else None,
        "first_try_interval": wilson(passed_first, len(tried)), "comparable_from": COMPARABLE,
        "refusals": dict(refusals.most_common()),
        "land": dict(land.most_common()),
        "reviews": dict(reviewed.most_common()),
        "cost_usd": round(sum(costs), 4), "cost_p90_usd": _p90(costs),
        "by_size": rates(by_size), "by_agent": rates(by_agent),
        "flow": {"lead_time_h": _summary(flows["lead_time_h"]), "wait_h": _summary(flows["wait_h"]),
                 "review_wait_h": _summary(flows["review_wait_h"]),
                 "reopened": sorted(i["id"] for i in items.values() if i["reopened"]),
                 "reverted": sorted(i["id"] for i in items.values() if i["reverted"])},
        "ledger": str(runs_dir(pkg)) if runs_dir(pkg) else None,
    }
