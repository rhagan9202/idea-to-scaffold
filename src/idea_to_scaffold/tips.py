"""What each claim's branch tip says (`its claims`, and the claims in `its status`), conflicts between claims, and
`its release`.

The tips are read once, through `Tips`, in a fixed number of git processes whatever the number of claims: one
`for-each-ref` for every tip's last commit, one `log` for the commits each tip has that the base doesn't (how far
ahead it is, and the files its own commits change), one `cat-file --batch` for the backlog at each tip, and one
`merge-tree --stdin` for the dry-run merges. A claim is merged against the base, and against another claim only when
their own commits change a file in common: two claims that change no file in common can't conflict with each other
(what one of them shares with the base's newer commits is its conflict with the base). Each dry-run merge is cached
in the state folder by the two commits' ids, so it never runs twice. Git older than 2.40 has no `merge-tree --stdin`:
the merges then run one at a time, still only where files overlap."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import claims as cl
from . import gitx
from .backlog import (
    BACKLOG,
    blocked_by,
    parse_backlog,
)
from .cache import Cache
from .contract import (
    SCHEMA,
    WorkError,
)
from .package import Package
from .view import View, closed_ids, view

REF_FORMAT = "%(refname)%00%(objectname)%00%(objectname:short)%00%(committerdate:iso-strict)%00%(subject)"
REF_SPACES = ("refs/heads/", "refs/remotes/", cl.ADOPTED_REFS)


@dataclass
class Tip:
    """One branch tip, as the read model saw it."""
    sha: str | None = None                 # None: the ref isn't there
    last_commit: dict | None = None
    ahead: int = 0                         # commits the base doesn't have
    files: frozenset[str] = field(default_factory=frozenset)  # what those commits change (both paths of a rename)


class Tips:
    """The claim and candidate branch tips, and the dry-run merges between them, read in a few git processes."""

    def __init__(self, root: Path, base: str | None, refs: list[str]):
        self.root = root
        self.base = base
        self.tips: dict[str, Tip] = {}
        known = _refs(root, refs)
        for ref in refs:
            entry = known.get(ref)
            self.tips[ref] = Tip(sha=entry[0], last_commit=entry[1]) if entry else Tip()
        if base is not None:
            self.base_sha = cl.git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}", check=False) or None
            own = _own_commits(root, self.base_sha, [t.sha for t in self.tips.values() if t.sha]) \
                if self.base_sha else {}
            for tip in self.tips.values():
                if tip.sha in own:
                    tip.ahead, tip.files = own[tip.sha]
        else:
            self.base_sha = None
        self._merges: dict[tuple[str, str], list[str] | None] = {}

    def tip(self, ref: str) -> Tip:
        return self.tips.get(ref) or Tip()

    def merge(self, pairs: list[tuple[str, str]]) -> None:
        """Run the dry-run merges for (ref, ref) pairs (or the base, as `None`) that aren't known yet."""
        wanted = {}
        for a, b in pairs:
            x, y = self._sha(a), self._sha(b)
            if x and y:
                wanted[(a, b)] = (x, y)
        found = merges(self.root, sorted(set(wanted.values())))
        for pair, shas in wanted.items():
            self._merges[pair] = found.get(shas)

    def conflicts(self, a: str | None, b: str | None) -> list[str] | None:
        """Files merging `b` into `a` would conflict on (`None` is the base), from `merge`."""
        return self._merges.get((a, b))

    def _sha(self, ref: str | None) -> str | None:
        return self.base_sha if ref is None else self.tip(ref).sha

    def backlogs(self, pkg: Package, refs: list[str]) -> dict[str, str | None]:
        """The backlog's text at each ref's tip (None where it isn't there), read in one process."""
        path = pkg.path_of(BACKLOG)
        shas = {ref: self.tip(ref).sha for ref in refs}
        specs = sorted({sha for sha in shas.values() if sha})
        if not specs or not path.parent.is_dir():
            return {ref: None for ref in refs}
        blobs = dict(zip(specs, read_blobs(path.parent, [f"{sha}:./{path.name}" for sha in specs]), strict=True))
        out = {}
        for ref, sha in shas.items():
            data = blobs.get(sha) if sha else None
            try:
                out[ref] = data.decode("utf-8") if data is not None else None
            except UnicodeDecodeError:
                out[ref] = None
        return out


def _refs(root: Path, wanted: list[str]) -> dict[str, tuple[str, dict]]:
    """Each ref's commit and last-commit summary (short and full hash, date and subject), from one for-each-ref."""
    patterns = sorted({*REF_SPACES, *(r for r in wanted if not r.startswith(REF_SPACES))})
    out = {}
    for line in cl.git(root, "for-each-ref", f"--format={REF_FORMAT}", *patterns, check=False).splitlines():
        parts = line.split("\0")
        if len(parts) == 5 and parts[3]:  # a commit (a ref to a tag or a tree has no committer date)
            out[parts[0]] = (parts[1], {"commit": parts[2], "sha": parts[1], "date": parts[3], "subject": parts[4]})
    return out


def _own_commits(root: Path, base: str, tips: list[str]) -> dict[str, tuple[int, frozenset[str]]]:
    """For each tip: how many commits it has that `base` doesn't, and the files those commits change. One `git log`
    lists every such commit of every tip with its parents and files; each tip's own are those its parents reach
    without leaving that list. A merge commit changes no file of its own (what it brings in is counted where it was
    made)."""
    tips = sorted(set(tips))
    if not tips:
        return {}
    proc = gitx.run(root, "log", "--stdin", "--no-renames", "--name-only", "-z", "--format=%x01%H %P",
                    input="\n".join([*tips, f"^{base}"]) + "\n")
    if proc.returncode != 0:
        return {t: (cl.ahead(root, t, base), frozenset()) for t in tips}
    parents: dict[str, list[str]] = {}
    changed: dict[str, list[str]] = {}
    for record in proc.stdout.split("\x01")[1:]:
        head, _, rest = record.partition("\0")
        ids = head.split()
        if not ids:
            continue
        parents[ids[0]] = ids[1:]
        changed[ids[0]] = [f for f in rest.lstrip("\n").split("\0") if f]
    out = {}
    for tip in tips:
        seen, todo = set(), [tip] if tip in parents else []
        while todo:
            sha = todo.pop()
            if sha in seen:
                continue
            seen.add(sha)
            todo += [p for p in parents[sha] if p in parents]
        out[tip] = (len(seen), frozenset(f for sha in seen for f in changed[sha]))
    return out


def read_blobs(folder: Path, specs: list[str]) -> list[bytes | None]:
    """The content of each `REV:PATH` (a path relative to `folder` with `./`), or None where it isn't a file there,
    from one `git cat-file --batch`."""
    proc = gitx.run(folder, "cat-file", "--batch=%(objecttype) %(objectsize)",
                    input=("\n".join(specs) + "\n").encode("utf-8"), binary=True)
    data, pos, out = proc.stdout, 0, []
    for _ in specs:
        end = data.find(b"\n", pos)
        if end < 0:
            out.append(None)
            continue
        header = data[pos:end].split(b" ")
        pos = end + 1
        if len(header) == 2 and header[1].isdigit() and header[0] in (b"blob", b"tree", b"commit", b"tag"):
            size = int(header[1])
            out.append(data[pos:pos + size] if header[0] == b"blob" else None)
            pos += size + 1
        else:
            out.append(None)
    return out


def merges(root: Path, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], list[str] | None]:
    """The files merging the second commit into the first would conflict on ([] when it merges cleanly, None when
    git can't tell), for each (commit, commit) pair, cached by their ids in the state folder."""
    cache = Cache(root, "merge")
    out: dict[tuple[str, str], list[str] | None] = {}
    todo = []
    for pair in pairs:
        hit = cache.get(f"{pair[0]} {pair[1]}")
        if isinstance(hit, list):
            out[pair] = hit
        else:
            todo.append(pair)
    if todo:
        found = _merge_batch(root, todo)
        out.update(found)
        for (a, b), files in found.items():
            if files is not None:
                cache.put(f"{a} {b}", files)
        cache.save()
    return out


def _merge_batch(root: Path, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], list[str] | None]:
    """Dry-run merges in one `git merge-tree --stdin` (git 2.40 or later), else one at a time."""
    proc = gitx.run(root, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", "--stdin",
                    input="".join(f"{a} {b}\n" for a, b in pairs))
    if proc.returncode == 0:
        fields, out, at = proc.stdout.split("\0"), {}, 0
        for pair in pairs:
            if at + 1 >= len(fields) or fields[at] not in ("0", "1"):
                break
            status, at = fields[at], at + 2  # the status (1: clean, 0: conflicts), then the tree
            files = []
            while at < len(fields) and fields[at]:
                files.append(fields[at])
                at += 1
            at += 1  # the empty field that ends the record
            out[pair] = [] if status == "1" else sorted(set(files))
        if len(out) == len(pairs):
            return out
    return {pair: cl.conflicting_files(root, *pair) for pair in pairs}


def claims_payload(pkg: Package, base: str | None = None, seen: View | None = None) -> dict:
    """`its claims`. `seen` is a view the caller read already."""
    if not cl.in_git(pkg.root):
        raise WorkError("not_git", "claims need a git repository")
    v = seen or view(pkg, base)
    claims = cl.list_claims(pkg.root, closed_ids(v.items), {i.id for i in v.items})
    out = [c.to_dict() for c in claims]
    if v.base is not None:
        refs = [cl.claim_ref(c) for c in claims] + [x["ref"] for c in claims for x in c.candidates]
        tips = Tips(pkg.root, v.base, refs)
        _add_conflicts(tips, claims, out)
        texts = tips.backlogs(pkg, [cl.claim_ref(c) for c in claims])
        for c, d in zip(claims, out, strict=True):
            d.update(_tip(c, d, v, tips, texts[cl.claim_ref(c)]))
    return {"schema": SCHEMA, "ok": True, "base": v.base, "claims": out}


def _tip(claim: cl.Claim, entry: dict, v: View, tips: Tips, text: str | None) -> dict:
    """What the claim branch's own tip says: its item's status there, its last commit, and whether `its land` would
    take it now (and if not, why). This is what the lead needs and can't see from the integration branch."""
    item = next((i for i in parse_backlog(text) if i.id == claim.id), None) if text else None
    status = item.status if item else None
    last = tips.tip(cl.claim_ref(claim)).last_commit
    planned = next((i for i in v.items if i.id == claim.id), None)
    waiting = blocked_by(planned, v.items) if planned else []
    candidates = [_candidate_tip(c, tips) for c in claim.candidates]
    if claim.orphaned:
        state = "orphaned"
    elif claim.finished:
        state = "finished"
    elif claim.candidates:  # adopted: land runs the done gate on the vendor's branches, so they are what counts
        ahead = [c for c in candidates if c["ahead"]]
        state = ("no_commits" if not ahead else "waiting" if waiting
                 else "conflicts" if all(c["conflicts_with_base"] for c in ahead) else "ready_to_land")
        if ahead and not entry.get("ahead"):
            last = ahead[0]["last_commit"]
    elif status == "blocked":
        state = "blocked"
    elif status != "done":
        state = "working"
    elif not entry.get("ahead"):
        state = "no_commits"
    elif entry.get("conflicts_with_base"):
        state = "conflicts"
    elif waiting:
        state = "waiting"
    else:
        state = "ready_to_land"
    return {"tip_status": status, "blocked_reason": (item.get("Blocked") or None) if item else None,
            "last_commit": last, "state": state, "waiting_on": waiting, "candidates": candidates}


def _candidate_tip(cand: dict, tips: Tips) -> dict:
    """An adopted candidate as `its status` shows it: its commits, its last one, and its conflicts with the base."""
    tip = tips.tip(cand["ref"])
    return {**cand, "ahead": tip.ahead, "exists": tip.sha is not None, "last_commit": tip.last_commit,
            "conflicts_with_base": (tips.conflicts(None, cand["ref"]) or []) if tip.ahead else []}


def _add_conflicts(tips: Tips, claims: list[cl.Claim], out: list[dict]) -> None:
    """Dry-run merges (nothing changes): which active claims would conflict with the integration branch, or with
    each other, if merged. Only claims with commits of their own can conflict, and two claims only where their own
    commits change a file in common."""
    pairs = list(zip(claims, out, strict=True))
    for c, d in pairs:
        d["ahead"] = tips.tip(cl.claim_ref(c)).ahead
        d["conflicts_with_base"] = []
        d["conflicts_with"] = []
    active = [(c, d) for c, d in pairs if not c.finished and d["ahead"]]
    files = [tips.tip(cl.claim_ref(c)).files for c, _ in active]
    overlapping = [(i, j) for i in range(len(active)) for j in range(i + 1, len(active)) if files[i] & files[j]]
    candidates = [x["ref"] for c in claims for x in c.candidates if tips.tip(x["ref"]).ahead]
    ref = [cl.claim_ref(c) for c, _ in active]
    tips.merge([(None, r) for r in ref] + [(None, r) for r in candidates] + [(ref[i], ref[j]) for i, j in overlapping])
    for (_, d), r in zip(active, ref, strict=True):
        d["conflicts_with_base"] = tips.conflicts(None, r) or []
    for i, j in overlapping:
        found = tips.conflicts(ref[i], ref[j])
        if found:
            (a, da), (b, db) = active[i], active[j]
            da["conflicts_with"].append({"id": b.id, "files": found})
            db["conflicts_with"].append({"id": a.id, "files": found})


def release(pkg: Package, ident: str, *, force: bool = False, remote: bool = False) -> dict:
    if not cl.in_git(pkg.root):
        raise WorkError("not_git", "claims need a git repository")
    v = view(pkg)
    try:
        result = cl.release_claim(pkg.root, ident, force=force, remote=remote, base_ref=v.base,
                                  closed=closed_ids(v.items))
    except cl.GitError as exc:
        raise WorkError("git_error", str(exc), details={"id": ident}) from exc
    return {"schema": SCHEMA, "ok": True, **result}
