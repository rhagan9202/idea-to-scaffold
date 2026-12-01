# Stage 7 — Agent instructions and manifest

Using the approved package:

1. Write `AGENTS.md` with exactly these sections, in order: **Project**, **Source of truth**, **Stack & commands**, **Repository layout**, **How to work**, **Conventions**, **Boundaries**, **Playbooks**. Keep its prose under 4,000 characters, outside the commands list and code blocks: an agent reads it on every task, so hold only what it needs to work an item, and point to the planning docs rather than repeating them. Leave the lead's workflow (parallel claims, landing, briefs, held-out tests) out: the scaffold puts it in `HANDOFF.md`. Say that the requirements and their IDs bind, that on conventions, commands, file paths and layout the code wins (the agent lists each mismatch in its pull request), and that a test or requirement that looks wrong is a reason to stop and say so, which is a good outcome, not a failure. Fill in the stack's commands (primer, Stacks). Say that agents begin at `docs/planning/README.md` (the generated index) and take work only from `07-backlog.md`. Use these **How to work** steps, changing only the commands and test-name style to the stack's:
   ```markdown
   1. `its next` prints the next ready item; `its start <ID>` sets it `in-progress`. Without `its`, take the first `todo` item in `07-backlog.md` whose dependencies are `done` and set its **Status** to `in-progress` by hand.
   2. Follow its links to the requirements it satisfies and their acceptance criteria. `its show <ID>` prints any ID's definition.
   3. The requirements are the goal and the tests are the evidence. Write tests that prove each acceptance criterion, named after it: `test_fr_001_ac2_rejects_duplicates` for the second criterion of FR-001.
   4. While you work, run the item's **Verify** command, not the whole suite again and again. Finish with `its done <ID>`: it runs Verify, test and lint, and refuses deleted or weakened tests, new skips, and changes outside the item's **Touches**. Commit as `<type>(<scope>): <summary> [T-n.m]` with `Refs: FR-xxx` in the body.
   5. Found more work? `its propose "Title" --satisfies FR-xxx`. Don't pick item numbers yourself or keep TODO lists anywhere else.
   6. If a test, the Verify command or a requirement looks wrong, or they contradict each other, stop and say so: `its block <ID> --reason "..."`. That is a good outcome, not a failure. Never make a test pass in a way the requirement doesn't call for, and never change `tests/acceptance/`.
   7. Don't edit `docs/planning/` on an item's branch: `its` changes the backlog for you, and the gate refuses any other planning change there, clarifications too. Ask as in step 6.

   On a claim branch (`its start <ID> --worktree` makes one), the branch is the claim: don't set the item `in-progress`, commit `done` with the work, and run `its done` with no ID.
   ```
   Under **Boundaries**, list what needs a person first: a new runtime dependency or service, a schema or public API change, any change to a planning doc (the lead makes it on the integration branch), secrets, CI deploy steps or licensing.
2. Write `package.yaml`:
   ```yaml
   spec_version: "0.1"
   profile: lite    # or full, if we chose a full plan
   project: {name, slug, summary, license}
   stack: {language, runtime, framework, package_manager, test, lint}
   agents: [codex, claude, copilot, cursor]
   commands: {setup, test, lint, run, acceptance}   # the stack's, from the primer's Stacks table
   artifacts: {<path>: <status>, ...}
   first_task: ""   # optional; HANDOFF names it. Otherwise agents run `its next`
   components:      # only with a Repository components table in the architecture; one entry for each row
     web:
       path: apps/web
       language: typescript    # typescript or python
       commands: {setup: "pnpm install --frozen-lockfile", test: "pnpm test", lint: "pnpm lint", typecheck: "pnpm typecheck"}
     api:
       path: apps/api
       language: python
       commands: {setup: "uv sync", test: "uv run pytest", lint: "uv run ruff check ."}
   ```
   With `components`, each component's commands run from its own folder and `test` is required. The top-level `commands` then hold only what runs from the repository root for the whole repository; set one to `"true"` when there is nothing to run there.
   `slug` must be lowercase letters, digits and hyphens.
3. If this project has repeatable procedures beyond the defaults (implement-task, update-plan, write-adr), write extra playbooks at `playbooks/<name>.md` with front matter including a one-sentence `description`, and a numbered procedure ending in a done-check.
4. Revise until I approve.
