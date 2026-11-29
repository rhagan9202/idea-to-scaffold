# AGENTS.md — <Project Name>

> Canonical instructions for every coding agent (Codex, Claude Code, Copilot, Cursor).
> Tool-specific files point here. Edit this file, not them.

## Project
<!-- One paragraph: what it is, who it's for, the core value. -->

## Source of truth
Planning docs live in `docs/planning/`. **Start at `docs/planning/README.md`**, the generated index: it lists
every doc and where every ID is defined, so follow its links rather than searching. `07-backlog.md` is **the only
list of work items** (T-n.m), and `adr/` holds the decisions already made.

Requirements and IDs in `approved` docs are binding. If the code needs to diverge from one, or one needs
clarifying, stop and say so (step 6 below) instead of diverging silently: the planning docs change on the
integration branch, through the lead (`docs/playbooks/update-plan.md`). `draft` docs are guidance.

On conventions, commands, file paths and layout, the code wins: when this file or a doc disagrees with the code,
follow the code and list each mismatch in your pull request or result.

## Stack & commands
- **Language / runtime:** <language> <runtime>
- **Framework:** <framework>
<!-- its:commands (generated from package.yaml by `its link`; edit package.yaml, not this block) -->
- **Setup:** `<setup>`
- **Test:** `<test>`
- **Lint:** `<lint>`
- **Run:** `<run>`
<!-- /its:commands -->

## Repository layout
```text
src/            application code
tests/          automated tests, mirroring src/
docs/planning/  planning package (source of truth)
docs/playbooks/ repeatable procedures for agents
```

## How to work
1. `its next` prints the next ready item; `its start <ID>` sets it `in-progress`. Without `its`, take the first `todo` item in `07-backlog.md` whose dependencies are `done` and set its **Status** to `in-progress` by hand.
2. Follow its links to the requirements it satisfies and their acceptance criteria. `its show <ID>` prints any ID's definition.
3. The requirements are the goal and the tests are the evidence. Write tests that prove each acceptance criterion, named after it: `test_fr_001_ac2_rejects_duplicates` for the second criterion of FR-001.
4. While you work, run the item's **Verify** command, not the whole suite again and again. Finish with `its done <ID>`: it runs Verify, test and lint, and refuses deleted or weakened tests, new skips, and changes outside the item's **Touches**. Commit as `<type>(<scope>): <summary> [T-n.m]` with `Refs: FR-xxx` in the body.
5. Found more work? `its propose "Title" --satisfies FR-xxx`. Don't pick item numbers yourself or keep TODO lists anywhere else.
6. If a test, the Verify command or a requirement looks wrong, or they contradict each other, stop and say so: `its block <ID> --reason "..."`. That is a good outcome, not a failure. Never make a test pass in a way the requirement doesn't call for, and never change `tests/acceptance/`.
7. Don't edit `docs/planning/` on an item's branch: `its` changes the backlog for you, and the gate refuses any other planning change there, clarifications too. Ask as in step 6.

On a claim branch (`its start <ID> --worktree` makes one), the branch is the claim: don't set the item `in-progress`, commit `done` with the work, and run `its done` with no ID.

## Conventions
<!-- Style guide, naming, error handling, logging, test style. Keep it to bullets. -->
- 

## Boundaries
Ask a human before you:
- add a new runtime dependency or service
- change the data schema or a public API contract
- change a planning doc: ask instead (step 6); the lead changes it on the integration branch
- touch secrets, credentials, CI deploy steps or licensing

Never commit secrets.

## Playbooks
- `docs/playbooks/implement-task.md` — one task from the plan to a reviewed commit
- `docs/playbooks/update-plan.md` — ask for a change to the planning docs (the lead makes it)
- `docs/playbooks/write-adr.md` — record an architecture decision
