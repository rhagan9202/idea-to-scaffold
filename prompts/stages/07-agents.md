# Stage 7 — Agent instructions and manifest

Using the approved package:

1. Write `AGENTS.md` with exactly these sections, in order: **Project**, **Source of truth**, **Stack & commands**, **Repository layout**, **How to work**, **Conventions**, **Boundaries**, **Playbooks**. Keep its prose under 4,000 characters, outside the commands list and code blocks: an agent reads it on every task, so hold only what it needs to work an item, and point to the planning docs rather than repeating them. Leave the lead's workflow (parallel claims, landing, briefs, held-out tests) out: the scaffold puts it in `HANDOFF.md`. Say that the requirements and their IDs bind, that on conventions, commands, file paths and layout the code wins (the agent lists each mismatch in its pull request), and that a test or requirement that looks wrong is a reason to stop and say so, which is a good outcome, not a failure. Fill in real commands for the chosen stack. Start from the AGENTS.md template conventions: agents begin at `docs/planning/README.md` (the generated index), take work only from `07-backlog.md` (`its next`), set an item's Status with `its start` and `its done` (or by hand, in the same commit as the work), add discoveries as `proposed` items, and follow ID links rather than copying text. Commit convention: `<type>(<scope>): <summary> [T-n.m]` with `Refs: <IDs>` in the body.
2. Write `package.yaml`:
   ```yaml
   spec_version: "0.1"
   profile: lite    # or full, if we chose a full plan
   project: {name, slug, summary, license}
   stack: {language, runtime, framework, package_manager, test, lint}
   agents: [codex, claude, copilot, cursor]
   commands: {setup, test, lint, run}
   artifacts: {<path>: <status>, ...}
   first_task: ""   # optional; HANDOFF names it. Otherwise agents run `its next`
   ```
   `slug` must be lowercase letters, digits and hyphens.
3. If this project has repeatable procedures beyond the defaults (implement-task, update-plan, write-adr), write extra playbooks at `playbooks/<name>.md` with front matter including a one-sentence `description`, and a numbered procedure ending in a done-check.
4. Revise until I approve.
