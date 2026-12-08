# Stage 6 — Project plan and backlog

Using everything approved so far:

1. Define milestones in `planning/06-project-plan.md`. **M1 is always a walking skeleton**: the app builds, tests and lint run, CI is green, and one trivial path works end to end. Each milestone gets a demoable outcome, the features it delivers, and exit criteria. Add a **Sequencing** section (order, what can run in parallel) and a **Risks** table (risk, likelihood, impact, mitigation). **Do not list tasks in this file.**
2. Write `planning/07-backlog.md`, the only list of work items, in priority order under a `## Items` heading. Each item:
   ```markdown
   ### T-1.1 — Short title
   - **Milestone:** M1
   - **Status:** todo
   - **Satisfies:** FR-001, NFR-002
   - **Depends on:** —
   - **Do:** what to build
   - **Done when:** how a test or reviewer can tell
   - **Verify:** `command that proves it` (or a test ID, or `manual: ...`)
   - **Touches:** `src/store/`, `tests/test_store.py`
   - **Components:** api
   ```
   - Number items `T-<milestone>.<n>`; with no milestones (a lite plan), `T-1.<n>`. Keep each small enough for one coding-agent session (about half a day of human work or less, and about three code files; tests and fixtures don't count).
   - Use `Status: todo` for agreed work. Put ideas that aren't scheduled at the end with `Milestone: —` and `Status: proposed`.
   - Give every `todo` item a `Verify` and a `Touches`. `Verify` is one command in backticks that runs the item's own tests, in the stack's form (primer, Stacks); `its done` runs it, and the gate runs it again with no network, so it must not download anything or build a container image. `Touches` is the item's scope: every path it may change, its tests and fixtures included. The gate refuses a change outside it, and items whose Touches overlap don't run at the same time. Planning docs are never in Touches: an agent asks the lead to change them.
   - `Components` is only for a repository with components (the architecture's Repository components table): give every `todo` item the names of the ones it changes, separated by commas, spelled as in that table. Its Touches lie inside those components' folders, and its Verify, if it has one, runs from the repository root (`uv run --project apps/api pytest apps/api/tests/test_store.py`). An item with no Verify is checked by its components' own test commands. Leave the line out when the repository is one program.
   - Only list a dependency in `Depends on` when the item really needs the other one first; false dependencies stop parallel work.
3. Check traceability and report: any Must FR not covered by a backlog item, any item that satisfies nothing, any dependency on an item that doesn't exist, any `todo` item without a Verify command or a Touches line, and, with components, any `todo` item that names none or names one the architecture doesn't have.
4. Revise until I approve both files.
