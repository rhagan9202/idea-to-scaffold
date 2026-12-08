---
id: backlog
title: Backlog
status: draft
version: 0.1
updated: YYYY-MM-DD
depends_on: [project-plan, requirements]
---

# Backlog

The backlog is the **only** list of work items for this project. Items are in priority order: the first `todo`
item whose dependencies are `done` is next.

**Rules**
- One `### T-n.m — Title` heading per item. Permanent IDs are never reused or renumbered; only placeholder IDs (`T-new-...`) get renumbered, by `its renumber`.
- `Status` is one of: `proposed` (suggested, not agreed), `todo`, `in-progress`, `blocked`, `done`, `dropped`.
- `Milestone` is a milestone from the [project plan](06-project-plan.md), or `—` if unscheduled.
- `Satisfies` lists the requirements the item delivers. Agents may add new items with `Status: proposed`
  and may change the `Status` of the item they are working on; anything else needs a human.
- New items proposed by an agent get a placeholder ID, `T-new-<short-name>` (lowercase letters, digits and hyphens),
  so agents on parallel branches never pick the same number. `its propose` puts each one in its own file under
  `proposals/`, so branches that propose items never conflict; `its promote` gives it a permanent `T-n.m` ID and
  schedules it.
- `Verify` is how `its done` checks the item: the whole value is one command in backticks that runs the
  item's tests (`` `node --test tests/store.test.js` ``, `` `uv run pytest tests/test_store.py` ``), or
  `manual: ...`. Without one, `its done` runs only the project's test and lint. The gate runs it again with no
  network: it must not download anything or build a container image.
- `Touches` is the item's scope: the paths or globs it may change, tests and fixtures included. `its done`,
  `its land` and the PR gate refuse a branch that changes anything else, and items whose Touches overlap
  don't run at the same time. Every open item needs one; a new scaffold enforces it
  (`gate.checks.no_touches`). Planning docs are the lead's: an item's branch doesn't change them.
- `Components` is only for a package that declares `components` in `package.yaml`: the names of the ones the
  item changes, separated by commas. Every open item needs it then; `its validate` refuses one without it, or
  one that names a component the package doesn't declare.
- Update the item's status in the same commit as the work. On a claim branch (`its/<ID>-...`) the branch
  itself marks the item as taken, so only `done` (or `blocked`) is committed.

## Items

### T-1.1 — Project setup verified
- **Milestone:** M1
- **Status:** todo
- **Satisfies:** NFR-001
- **Depends on:** —
- **Do:** Confirm the test and lint commands pass on the fresh scaffold (`its start --worktree` runs the setup command first); commit the lockfile setup writes; make the smoke test in `tests/` run the real entry point. The scaffold already wrote CI; changing it is the lead's job, on the integration branch.
- **Done when:** Test and lint pass on a fresh checkout, the lockfile is committed, and CI passes on push.
- **Verify:** `<test command>`
- **Touches:** `tests/`

### T-1.2 — <title>
- **Milestone:** M2
- **Status:** todo
- **Satisfies:** FR-001
- **Depends on:** T-1.1
- **Do:** 
- **Done when:** 
- **Verify:** 
- **Touches:** 
