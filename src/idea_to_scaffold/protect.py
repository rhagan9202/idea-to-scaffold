"""`its protect`: make the trusted gate's two jobs required checks on the integration branch (phase 21).

`its-gate.yml` (scaffolded, `pull_request_target`) runs the done gate from the base branch, where a pull request can't
change it, but GitHub lets a pull request merge without it unless its checks are required. This sets them on the
integration branch's protection with the GitHub CLI: `its gate: changes` and `its gate: held-out`, each tied to the
GitHub Actions app (`app_id` 15368), so another app or a commit status of the same name can't stand in for them.
An existing protection keeps everything else: only its required checks change, the two added to the ones it had (or
tied to GitHub Actions, when they were there from any source).

It needs `gh` signed in as someone with admin rights on the repository, and branch protection, which GitHub offers
on public repositories and, for private ones, on paid plans (Pro, Team, Enterprise): GitHub's refusal is passed on.
`its scaffold --github` runs it on the repository it creates, and only warns when it can't.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from . import claims as cl
from .contract import WorkError
from .package import Package
from .view import integration_branch

ACTIONS_APP = 15368  # the GitHub Actions app: a required check of its must come from a workflow run
CHECKS = ("its gate: changes", "its gate: held-out")  # the job names in its-gate.yml


def _gh(root: Path, *args: str, body: str | None = None) -> subprocess.CompletedProcess:
    gh = shutil.which("gh")
    if gh is None:
        raise WorkError("github_failed", "its protect needs the GitHub CLI, gh, installed and signed in (gh auth login)")
    try:
        return subprocess.run([gh, *args], cwd=root, input=body, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorkError("github_failed", f"gh {' '.join(args[:2])} failed: {exc}") from exc


def _fail(proc: subprocess.CompletedProcess, what: str) -> WorkError:
    text = (proc.stderr or proc.stdout).strip()
    hint = ""
    if "Upgrade to GitHub Pro" in text or "make this repository public" in text:
        hint = ("; GitHub offers branch protection on a private repository only on a paid plan: make the repository "
                "public, or upgrade it, then run its protect again")
    elif "HTTP 403" in text or "HTTP 404" in text:
        hint = "; it takes admin rights on the repository (gh auth status shows who gh is signed in as)"
    return WorkError("github_failed", f"{what} failed: {text}{hint}")


def repository(root: Path, repo: str | None) -> str:
    """`owner/name`: `repo`, else the repository gh finds for the checkout (its remote)."""
    if repo:
        return repo.strip()
    proc = _gh(root, "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise _fail(proc, "finding the GitHub repository (gh repo view)")
    return proc.stdout.strip()


def _check(context: str, app_id: object) -> dict:
    """A required check as GitHub takes it: an `app_id` only when it names one (null is "any source", left out)."""
    return {"context": context, **({"app_id": app_id} if isinstance(app_id, int) else {})}


def _merged(existing: list[dict]) -> tuple[list[dict], list[str]]:
    """The branch's required checks with `CHECKS` tied to GitHub Actions, and which of them that changed: one that
    was missing, or was there from any source or another app (a commit status of that name could pass it)."""
    checks: list[dict] = []
    changed: list[str] = []
    for c in existing:
        context = str(c.get("context", ""))
        if context in CHECKS:
            if c.get("app_id") != ACTIONS_APP:
                changed.append(context)
            checks.append(_check(context, ACTIONS_APP))
        elif context:
            checks.append(_check(context, c.get("app_id")))
    for context in CHECKS:
        if context not in {c["context"] for c in checks}:
            checks.append(_check(context, ACTIONS_APP))
            changed.append(context)
    return checks, [c for c in CHECKS if c in changed]


def _enabled(existing: dict, key: str) -> bool:
    value = existing.get(key)
    return bool(value.get("enabled")) if isinstance(value, dict) else False


def _carried(existing: dict) -> dict:
    """The rest of a branch's protection, as read, in the shape GitHub takes it back (a PUT replaces it all)."""
    reviews = existing.get("required_pull_request_reviews")
    if isinstance(reviews, dict):
        reviews = {k: reviews[k] for k in ("dismiss_stale_reviews", "require_code_owner_reviews",
                                           "required_approving_review_count", "require_last_push_approval")
                   if k in reviews}
    restrictions = existing.get("restrictions")
    if isinstance(restrictions, dict):
        restrictions = {kind: [e.get("slug") if kind != "users" else e.get("login") for e in restrictions.get(kind) or []]
                        for kind in ("users", "teams", "apps")}
    body = {"enforce_admins": _enabled(existing, "enforce_admins"), "required_pull_request_reviews": reviews,
            "restrictions": restrictions if isinstance(restrictions, dict) else None}
    for key in ("required_linear_history", "allow_force_pushes", "allow_deletions", "block_creations",
                "required_conversation_resolution", "lock_branch", "allow_fork_syncing"):
        if key in existing:
            body[key] = _enabled(existing, key)
    return body


def protect(pkg: Package, *, repo: str | None = None, branch: str | None = None, dry_run: bool = False) -> dict:
    """Require `CHECKS` on `branch` (default: the integration branch) of `repo`. Returns what was set: `repo`,
    `branch`, `checks` (all the branch's required checks after), `added`, and `created` when the branch had no
    protection before."""
    if not cl.in_git(pkg.root):
        raise WorkError("not_git", "its protect needs a git repository with a GitHub remote")
    name = repository(pkg.root, repo)
    branch = branch or integration_branch(pkg)
    path = f"repos/{name}/branches/{branch}/protection"
    current = _gh(pkg.root, "api", path)
    wanted = [{"context": c, "app_id": ACTIONS_APP} for c in CHECKS]
    out = {"repo": name, "branch": branch, "dry_run": dry_run}
    if current.returncode == 0:
        existing = json.loads(current.stdout or "{}")
        had = existing.get("required_status_checks")
        checks, added = _merged((had or {}).get("checks") or [])
        out.update(created=False, added=added, checks=[c["context"] for c in checks])
        if not added or dry_run:
            return out
        if had is None:  # protected, but with no required checks: GitHub has no endpoint to add the first one
            body = {**_carried(existing), "required_status_checks": {"strict": False, "checks": checks}}
            proc = _gh(pkg.root, "api", "-X", "PUT", path, "--input", "-", body=json.dumps(body))
        else:
            proc = _gh(pkg.root, "api", "-X", "PATCH", f"{path}/required_status_checks", "--input", "-",
                       body=json.dumps({"strict": bool(had.get("strict")), "checks": checks}))
        if proc.returncode != 0:
            raise _fail(proc, f"setting the required checks on {name} {branch}")
        return out
    if "Branch not protected" not in (current.stderr + current.stdout):
        raise _fail(current, f"reading {name} {branch}'s protection")
    body = {"required_status_checks": {"strict": False, "checks": wanted}, "enforce_admins": False,
            "required_pull_request_reviews": None, "restrictions": None}
    out.update(created=True, added=list(CHECKS), checks=list(CHECKS))
    if not dry_run:
        proc = _gh(pkg.root, "api", "-X", "PUT", path, "--input", "-", body=json.dumps(body))
        if proc.returncode != 0:
            raise _fail(proc, f"protecting {name} {branch}")
    return out
