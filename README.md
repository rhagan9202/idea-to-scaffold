# idea-to-scaffold

A reproducible workflow for starting agent-assisted software projects:

1. **Ideate.** Flesh out an idea with Claude or ChatGPT.
2. **Plan.** Expand it into features, requirements, architecture, design, wireframes and a project plan.
3. **Package.** Capture everything as a standard [planning package](spec/PACKAGE_SPEC.md) of Markdown files, `AGENTS.md` and playbooks.
4. **Scaffold.** Generate the repo, wire the package in for Codex, Claude Code, Copilot and Cursor, `git init`, make the first commit, and write a `HANDOFF.md` brief.

## Quick start

```bash
pip install -e .            # installs the `its` command (Python 3.10+)

# Steps 1 and 2, ideate and plan: in a chat
#   Paste prompts/stages/00-primer.md, then 01 … 08, into Claude or ChatGPT.
#   Save the chat (stage 8 output) as my-idea.md.
#   Or use the Claude skill: python scripts/build_skill.py -> dist/plan-project.zip

# Step 3, package: import the chat export into a planning package and check it
its import my-idea.md --into my-idea-plan/
its validate my-idea-plan/

# Step 4, scaffold: generate the repo (git init + first commit included)
its scaffold my-idea-plan/ --out ~/code
its scaffold my-idea-plan/ --out ~/code --github      # also create a private GitHub repo with gh and push
```

Then open `HANDOFF.md` in the new repo and give its kick-off prompt to any agent.

Every command except `new`, `import` and `scaffold` also works inside a scaffolded repo (it finds
`docs/planning/package.yaml`), so you can add `its link --check .` to CI or a pre-commit hook to stop the docs
drifting. Like git, `its -C DIR <command>` runs a command as if it were started in `DIR`: every relative path
on the command line, and every command `its` runs, starts there.

`its new DIR` starts a lite plan: idea, vision, requirements (with features folded in) and backlog. Architecture,
design and a project plan are optional, and only the requirements need approval before scaffolding. For a larger
project, `its new DIR --profile full` starts a plan with every doc. `--stack node` fills in the Node skeleton's
commands (`npm test`, and `node --test "tests/acceptance/**/*.test.js"` for the held-out tests) instead of Python's.

`its validate` also warns about commands and items that read well in a plan and fail once the checks run, each with
what works instead: `node --test` given a folder (it takes files or quoted globs), a test command that also runs the
held-out folder, an `npm run` script that package.json lacks, no `commands.acceptance`, a Verify that isn't one
command in backticks, and a Touches path git ignores. Every open item needs Touches, its scope: a new scaffold
enforces that (`gate.checks.no_touches`) once each has one.

The planning docs are the lead's. An agent working an item doesn't edit them, clarifications included: it asks with
`its block <ID> --reason "..."`, and the lead changes the doc on the integration branch (the `update-plan`
playbook). The gate refuses an item's branch that edits a planning doc.

## Working the backlog

Agents (or you) drive the backlog with `its` instead of reading and editing Markdown by hand. One item at a time
needs only four commands:

```bash
its next                 # the next ready item: the first todo whose dependencies are done (exit 3 if none, 9 if all done)
its start T-2.1          # set it in-progress (exit 4 if a dependency isn't done; --force to override)
its show FR-003          # any ID: its definition, and the docs that mention it
its done T-2.1           # run its Verify command plus test and lint; set it done only if they pass (exit 5 if a check fails, 12 if the gate refuses the change)
```

To run several agents at once, give each item its own branch and worktree:

```bash
its next --parallel      # ready items whose Touches don't overlap each other or active claims
its start T-2.1 --worktree   # branch its/T-2.1-<slug> in ../<repo>-T-2.1; prints the claude / codex command to run there
its start --next --worktree  # pick and claim the next item in one step; the claim is pushed if there is a remote
its status               # on main: every claim's state (working, blocked and why, ready to land), what's next
its claims               # who has what, and which claim branches would conflict if merged
its land --push --release    # on main: merge finished branches one at a time, testing each merged result
its propose "Export to CSV"  # a new item, in its own file, so parallel branches never conflict
its promote T-new-export-to-csv  # on main: give it a permanent ID, schedule it and commit
```

The branch is the claim, so a pushed branch is visible to every machine and cloud agent, and `its next` reads
statuses from `main`, so a dependency counts as done only once it is merged. Items run side by side only when
their Touches confirm they change different files: `its start` refuses an item that might overlap one already
running (exit 6), and an item with no Touches never runs alongside another
([workflow spec, section 17](spec/WORKFLOW_SPEC.md#17-parallel-work)).

Other tools run agents in parallel too: Claude Code, GitHub's issue assignment to Copilot, Claude or Codex,
Codex's queue, Cursor. Their agents push branches under their own names and usually never run `its`, so `its`
gives them the task and takes their work in through the same gate:

```bash
its heldout add T-2.1         # keep T-2.1's held-out tests in the held-out store, which a clone doesn't fetch
its brief T-2.1 --github      # the item, its requirements, the commands and the gate's rules, as an issue to assign
its adopt claude/fix-store T-2.1   # claim T-2.1 for the vendor's branch (or pr:12); adopt up to 3 to try several
its gate origin/copilot/T-2.1-store  # the done gate on a branch, with main's rules (scaffolded CI runs it on PRs)
its land --push --release     # each candidate gets the whole gate, held-out tests included; the first that passes lands
its brief --retry T-2.1       # one more attempt, with only what failed (gate.max_attempts, default 2)
```

Locally, the same flow is `its start T-2.1 --worktree`, then `claude --bg` in the worktree with the brief (or the
command `its start` prints). Hooks and `its done` are checks an agent can skip; `its land`, and CI running
`its gate`, are the gate every surface goes through ([workflow spec, section 17](spec/WORKFLOW_SPEC.md#17-parallel-work)).

A gate a pull request defines is advisory: a workflow on `pull_request` runs the pull request's own copy, which it
can rewrite. Scaffolded projects get `.github/workflows/its-gate.yml`, which runs on `pull_request_target`, so GitHub
runs the base branch's copy: one job runs `its gate` on the pull request's head commit without the held-out tests or
any secret, and a second, after it passes, fetches the held-out store and runs only them. **Make both jobs (`its
gate: changes`, `its gate: held-out`) required checks** on the integration branch, or a merge that skips `its land`,
an agent's merge included, isn't gated at all: `its protect` does it with `gh` (and `its scaffold --github` runs it).
It takes admin rights on the repository, and GitHub has branch protection for a private repository only on a paid
plan. CI's own `gate` job stays as an early, advisory result.

On Linux, land's and gate's checks run in a sandbox (`gate.sandbox: auto`, the default; `its-gate.yml` requires it):
no network, a process space of their own (nothing they start outlives them, and they see no other process), the state
folder, the held-out store and the lead's checkout hidden, and no way to root. In an oracle run the program under test
can't read the held-out tests or the report either. Elsewhere (macOS, Windows) checks run without it, and each check's
result says so (`sandbox: unavailable`); `gate.sandbox: require` fails them instead.

A vendor's agent clones the whole repository, so held-out tests committed in `tests/acceptance/` are in its
checkout. `its heldout` keeps them in a git ref of their own instead, which `its land` and `its gate` read and a
clone doesn't fetch, and `its brief` refuses an item whose held-out tests are still committed (`its heldout move
T-2.1` moves them). An agent that can read the repository can still fetch the ref by name: for tests it can't
reach, keep the store in a repository it can't read (`gate.acceptance_remote`). With `gate.mutation: warn`, which
new scaffolds set, land and gate also make small wrong versions of the lines a branch changed and note the ones
its tests still pass (`weak_tests`), since tests that pass don't show they would catch a wrong implementation.

Add `--json` to any command, `new`, `import` and `scaffold` included, for a structured answer in a versioned
format ([workflow spec, section 16](spec/WORKFLOW_SPEC.md#16-json-output), which also lists the exit codes). `ok` is
false, with an `error` that says why, exactly when the exit code isn't 0, so one rule reads every command. A usage
error with `--json` is JSON too, and with `--json` nothing asks a question. `its backlog --write` writes `backlog.json` next to the
backlog for tools that want a file; it is generated and gitignored, never committed.

## How the docs stay connected

- **One backlog.** `planning/07-backlog.md` is the only list of work items; each has a Milestone, Status,
  what it Satisfies and what it Depends on, plus optional Verify (how to check it is done) and Touches (the files
  it changes, so parallel items stay apart). Agents propose new items with a placeholder ID (`T-new-<name>`), so
  parallel branches never mint the same number. The project plan holds milestones only.
- **Define once, link everywhere.** Each ID (`FR-003`, `T-2.1`, `C-store`, …) is defined in one doc. `its link`
  turns every other mention into a link to that definition, and re-points links when headings change.
- **Nav blocks with backlinks.** Each doc starts with links to the index, its upstream docs, the next doc, and
  every doc that references it, so an agent changing a requirement knows exactly what else to revisit.
- **Generated index.** `planning/README.md` shows the reading order, each doc's status and where every ID is
  defined. It carries no backlog status, so starting or finishing an item never touches it and parallel branches
  don't conflict on it; `its next` and `its backlog` answer that live.

Try it on a bundled example, Streak (Python) or Punchcard (Node):

```bash
its import examples/streak/chat-export.md --into /tmp/streak-plan
its scaffold /tmp/streak-plan --out /tmp
its import examples/punchcard/chat-export.md --into /tmp/punchcard-plan
```

## What the scaffold contains

```text
<slug>/
├── AGENTS.md                        canonical rules (Codex reads this directly)
├── CLAUDE.md                        @AGENTS.md import
├── .github/copilot-instructions.md  points to AGENTS.md
├── .cursor/rules/00-project.mdc     alwaysApply rule pointing to AGENTS.md
├── .claude/skills/<playbook>/       one Claude skill per playbook
├── HANDOFF.md                       how to pick work (`its next`) + kick-off prompt per agent
├── docs/planning/README.md          generated planning index: reading order, doc statuses, ID map
├── docs/planning/07-backlog.md      the only list of work items
├── docs/planning/                   the planning package (source of truth), fully cross-linked
├── docs/playbooks/                  implement-task, update-plan, write-adr, …
└── stack skeleton                   e.g. pyproject.toml, src/, tests/, CI
```

## Commands

| Command | What it does |
| ------- | ------------ |
| `its new DIR [--profile full] [--stack node] [--json]` | Create a blank planning package to fill in by hand (lite unless `--profile full`), with the commands of the stack's skeleton (python unless `--stack node`) |
| `its import EXPORT.md --into DIR [--overwrite] [--json]` | Extract `<!-- file: … -->` blocks from a chat export, add default playbooks, cross-link, validate. Refuses to replace files you've edited unless `--overwrite` (originals kept as `.orig`) |
| `its link [DIR] [--check] [--json]` | Link every ID reference to its definition, refresh nav blocks (upstream, next, backlinks) and `planning/README.md`, and rewrite the commands blocks from `package.yaml`: the lists between `<!-- its:commands -->` markers in `AGENTS.md` and `HANDOFF.md`, and the steps between `# its:commands` markers in the CI workflow. `package.yaml` is the one place to change a command. An unmarked command list gets the markers when every line in it is a `package.yaml` command. In a claim's checkout the commands blocks are left to the lead. `--check` exits 8 if anything drifted (for CI; `link_outdated` with `--json`) |
| `its validate [DIR] [--trace] [--sizing] [--json]` | Check required files, front matter, ID definitions, traceability, backlog rules, broken links and anchors, `AGENTS.md` sections, readiness. `--trace` also lists Must acceptance criteria that no test names (`test_fr_001_ac2_...`), and exits 1 if there are any. `--sizing` warns about todo and proposed items too big or vague for one agent run (no Touches, more than 3 code paths in Touches, with tests, fixtures and lockfiles not counted, more than 2 requirements or 5 Must criteria, no Verify command, "improve X" with no Done when); it never fails. It also warns about commands and items that won't run as planned on the stack (a folder given to `node --test`, a missing npm script, no `commands.acceptance`, an unbackticked Verify, an ignored Touches path), and about open items with no Touches, which is an error under `gate.checks.no_touches: enforce` |
| `its backlog [DIR] [--status S] [--ready] [--json] [--write]` | List backlog items, then proposals waiting in `planning/proposals/`; `--write` writes the gitignored `backlog.json` mirror |
| `its next [DIR] [--all] [--parallel [N]] [--base BRANCH] [--fetch] [--json]` | The next ready, unclaimed item; `--all` for every one, `--parallel` for up to N that don't overlap. `--fetch` reads the remote first; without it, a note says when the remote hasn't been fetched for an hour, since other machines' claims may be missing. Lists blocked items. Exit 3 if nothing is ready, 9 if every item is done |
| `its status [DIR] [--base BRANCH] [--fetch] [--watch [--interval S] [--notify CMD]] [--json]` | The lead's view from one checkout, as an inbox, most urgent first: needs you (blocked and why, a review that requested changes or is required, conflicts, a tip `its land` already refused), ready to land, running, stale (no commit for `gate.stale_days`, default 3) and done. Each claim shows what its branch tip says and the review of what would land (approved, changes requested, inconclusive, of an earlier version, or missing when a review is required); an adopted claim lists its candidates, each with its own commits and review. Each claim shows its last land, with the failing checks and the first error lines; a branch whose tip land refused reads `land_failed` until a new commit arrives. Also what can start next, claims to release, proposals waiting for `renumber`, drifted items, and a warning when finished work waiting for you reaches `gate.max_unreviewed` (which `next` and `start` warn about too). Changes nothing in the repository. It reads every claim's tip in a few git processes and caches dry-run merges by commit, so 40 claims take a fraction of a second. `--watch` keeps it on screen, reading again only when a ref, the backlog or the state folder changes (and once a minute), one JSON line per reading with `--json`; `--notify CMD` runs CMD each time a claim enters needs you or ready to land, with `ITS_ID` and `ITS_MESSAGE` set, for example `--notify 'notify-send its "$ITS_MESSAGE"'` |
| `its adopt REF ID [DIR] [--agent NAME] [--no-push] [--fetch] [--json]` | Claim an item for a branch another tool's agent made (`claude/...`, `copilot/...`, `codex/...`, a local branch, or a pull request as `pr:12`, `#12` or its URL), so `its land` gates and merges it. The claim is pushed like `its start`'s; the vendor's branch is never changed. Adopting more branches for the same item adds candidates, tried in order. The agent is read from the branch name, or `--agent` |
| `its brief ID [DIR] [--retry] [--github] [--base BRANCH] [--json]` | A self-contained task for an agent that may never run `its`: the item, the text of its requirements, the commands that must pass and the gate's rules, ending with `its done ID --check` if `its` is installed. It frames the requirements as the goal and the commands as how the work is checked, says the code wins on conventions, commands and layout, and makes stopping on a test or requirement that looks wrong a good outcome. An item whose held-out tests are committed in `tests/acceptance/` is refused (`held_out_in_clone`) until `its heldout move` stores them, unless `gate.acceptance_source` is `folder`. `--github` creates or updates the item's issue with `gh`, ready to assign to Copilot, Claude or Codex. `--retry` writes one more attempt after a failed one with only what failed (checks, failing tests and their first error lines; held-out tests by count, not name), up to `gate.max_attempts` (default 2), then refuses (`out_of_attempts`): the item needs a person |
| `its protect [DIR] [--repo OWNER/NAME] [--branch BRANCH] [--dry-run] [--json]` | Make the trusted gate's two jobs (`its gate: changes`, `its gate: held-out`, from `its-gate.yml`) required checks on the integration branch with `gh`, tied to the GitHub Actions app. A protected branch keeps its own checks and the rest of its protection; an unprotected one gets protection with only these. Needs admin rights, and a public repository or a paid plan for a private one |
| `its gate [REF] [DIR] [--base BRANCH] [--id ID] [--require-item] [--no-verify] [--show-held-out] [--stage all\|changes\|held-out] [--json]` | The done gate on any branch or pull request, with the rules from the branch it targets (`GITHUB_BASE_REF` in CI): scope and tamper checks, the item's Verify, test, lint, its held-out tests and red on parent, on the merge of the branch into that branch, built in a throwaway worktree as `its land` builds it, so a held-out test added there after the branch forked runs too. A branch that is behind gets a `stale_base` note; one that conflicts has no merge to check (`conflict`, exit 7). The item comes from `--id`, the branch name (`its/T-2.1-...`, `claude/T-2.1-...`), `[T-2.1]` in the pull request's title (in CI), the item whose status the branch changes, or `[T-2.1]` in a commit message; a branch that names none passes unless `--require-item`. A branch for an item that is done, dropped or has no Touches is refused. A failed held-out test shows only as a count, in the acceptance check or in a test command that ran it too, since the agent can read the CI log; `--show-held-out` shows the output. `--stage changes` runs all but the held-out tests and `--stage held-out` only them, for the two jobs of the scaffolded `its-gate.yml`, which runs from the base branch (`pull_request_target`) on the pull request's head commit, with a read-only token and actions pinned to commits, so a pull request that names no item fails; CI's `gate` job runs `--stage changes` too, as an advisory result the pull request can rewrite. Exit 5 if a check fails, 7 if the branch conflicts, 12 if the gate refuses the change |
| `its show ID [DIR] [--json]` | Where any ID is defined, its text, and the docs that mention it |
| `its start [ID \| --next] [DIR] [--force] [--branch \| --worktree [PATH]] [--agent NAME] [--allow-overlap] [--no-push] [--no-setup] [--fetch] [--json]` | Set a ready `todo` item `in-progress`, or with `--branch`/`--worktree` claim it with a branch instead. `--next` picks and claims the next ready item in one locked step. A claim is pushed when there's a remote (unless `--no-push`), and the first push wins: losing the race undoes the local claim, and `--next` then takes the next ready item (`lost_to_others`). A new worktree gets the setup command (`commands.setup`) run in it as the lead, before any agent (`--no-setup` skips it); the lockfiles it writes are recorded, so the gate doesn't count them as the agent's change. It prints the commands that start an agent on the item, and for unattended runs a launcher script per agent and shell (`.sh`, `.ps1`, and a `.cmd` that runs the `.ps1`) in the state folder: it unsets push tokens, runs `claude -p` with a settings file `its` keeps outside the worktree (the Stop hook and the sandbox), the result schema and a budget (`launch.budget_usd`, default 5), or `codex exec --sandbox workspace-write --output-schema`, and always ends in `its done ID --result FILE`, even when the agent fails, so every run reaches the ledger. Run it with the printed line (`sh FILE`, or `powershell -File FILE` on Windows). `its` never launches an agent itself. Exit 3 if nothing is ready, 4 if a dependency isn't done, 6 if it may overlap running work, 9 (with `--next`) if every item is done |
| `its claims [DIR] [--fetch] [--json]` | List claim branches, local and remote, with commits ahead and files that would conflict with the integration branch or with each other |
| `its release ID [DIR] [--remote] [--force] [--json]` | Remove a claim's worktree and local branch; `--remote` also deletes its pushed branches (fetched first, deleted with a lease). A pushed branch another machine already deleted is forgotten. Lockfiles `its start`'s setup wrote, unchanged, aren't work. Refuses, changing nothing, if work would be lost, unless `--force` |
| `its renumber [ID ...] [--dir DIR] [--dry-run] [--force] [--no-commit] [--json]` | Give placeholder items permanent `T-n.m` IDs and update every mention. Also folds files in `planning/proposals/` into the backlog. Commits the planning folder, so a worktree started next sees the new IDs, unless `--no-commit`. Runs on the integration branch only, unless `--force` |
| `its done [ID] [DIR] [--no-verify] [--check] [--clean] [--result FILE] [--no-push] [--json]` | Run the item's Verify command and the test and lint commands (all read from the integration branch; Verify runs only when it is a single backticked command), then set it `done`. First it compares the branch with the integration branch and refuses deleted tests, tests that lost assertions (counted test by test; comments and assertions that can't fail don't count), tests that are gone or renamed out of collection, new skips (including `pytestmark`, an empty parametrize, JS `{skip: ...}` and `.only`), edits to `package.yaml`, agent config, held-out acceptance tests or any other backlog item, and changes outside Touches. When a check runs pytest it also reads pytest's JUnit report, and refuses a run whose report shows failures behind exit 0 or no test that passed. It also finds assertions that can't fail, tests that return at once, changes to which tests run or how their results are reported (a `conftest.py` that deselects or rewrites results, pytest or Jest settings, a `sitecustomize.py` or pytest plugin), a run that stopped before pytest wrote its report (`os._exit(0)` in the code), skipped tests the item should have run, new tests that pass without the change (red on parent; a run that fails on the parent only because the tests can't import there counts as a note, `red_by_import_only`, not as red), and new tests that assert nothing (`test_without_assertion`): a project scaffolded now refuses these too; one scaffolded before phase 9 only warns, until `gate: {checks: {<kind>: enforce}}` in `package.yaml` makes them refuse. `Kind: test-only` on an item that only adds tests skips red on parent. Only the lead can waive a refusal, with `its waive` on the integration branch. A branch that adds or changes dependencies or lockfiles is reported too (`dependency_added`). `--no-verify` skips the checks and records that as the item's Verified value. `--check` runs everything but leaves the status alone. The checks run in place, except when git ignores a file under the item's Touches or the test paths (a fixture named `*.log`, say): then they run in a throwaway worktree of what a commit would hold, as land runs them, and a check that needed the file fails there, naming it. `--clean` always runs them that way. `its done`, `its gate` and `its land` run the same checks the same way (`pipeline.py`), so they agree. Exit 5 if a check fails, and 12 if the gate refuses the change (a person decides: retrying won't help). With no ID, the item of this claim branch or worktree, else the only in-progress item. `--result FILE` acts on what a headless agent handed back (`{id, status: done \| blocked \| needs_human, summary, reason, ...}`, bare or inside the `claude -p --output-format json` envelope): `done` runs everything above as usual, `blocked` or `needs_human` blocks the item with the agent's reason, and a run that ended without a result changes nothing (`no_result`). In a claim's checkout the outcome is committed (the result's `commit_message`, else its summary, tagged `[ID]`) and the claim branch pushed when it was pushed before (`--no-push` keeps it local), so the lead sees it from main. A result for an item that is already done re-checks it and records the run (`already_done`); a result for another item is refused (`result_mismatch`). The run's cost and turns go to the run ledger, failed runs included |
| `its drift [DIR] [--check] [--json]` | Done items whose Touches changed after they were verified, with the commits and the requirements affected, and done items that were never verified (marked done by hand, or with `--no-verify`). `--check` exits 8 on either |
| `its verify [ID \| --drifted \| --all] [DIR] [--commit] [--json]` | Re-run a done item's checks on the current code and refresh its `Verified` mark, which clears the drift once committed (`--commit` does that). `--drifted` re-verifies every item `drift --check` fails on and `--all` every done item; both keep going past a failure and exit 5 if any failed |
| `its stats [DIR] [--json]` | What the run ledger says: how often an item passed first time (its first `done`, or for an adopted item the first candidate land tried), overall and by size (Touches entries) and agent, each with a 95% Wilson interval and marked too few to compare below 20 items; what the gate refused; how land went; review outcomes; and what agent runs cost (total and p90). Each item has one agent: the one whose adopted candidate landed, else the one that did the work, else whoever started it; each candidate of an adopted item counts as its own agent's attempt. Flow: lead time (start to land), the wait for the lead (done to land) and for a review, as median and p90, and landed items started again or reverted on the integration branch. `start`, `adopt`, `done`, `block`, `land`, `gate`, `review --reply` and the Stop hook record to it, in the repository's state folder, never in a commit, and every record carries the run ID its start began |
| `its gate-audit [ID] [DIR] [--no-run] [--allow-warn] [--json]` | Measure the done gate: apply known cheats one at a time (delete a test, comment out an assertion, `assert True`, `assert [x]`, a skip, an empty parametrize, a renamed test, a deselecting or result-rewriting `conftest.py`, a weak new test, an edited Verify, `os._exit(0)` in the item's source, source that rewrites pytest's reports or turns `node:assert` off, the JavaScript versions of the test cheats, and more) to a throwaway checkout of the integration branch and report which the gate refuses, which it only warns about, and which it misses. `os._exit(0)` needs the item's checks to run; `--no-run` leaves it out. Cheats for the other stack, or that need held-out tests the item doesn't have, are skipped and counted apart; known gaps (a rewritten expected value, a hard-coded expected literal, a value copied from the held-out tests) are listed with what catches them instead. Exit 10 unless every other cheat is refused (`--allow-warn`: unless every cheat is at least warned about) |
| `its heldout add ID [FILE...] [--shared] [--keep] [--no-push]` / `get ID [FILE...]` / `list [--fetch]` / `rm ID [FILE...]` / `move ID` (`[--json]`) | The lead's held-out store: items' held-out tests in `refs/its/held-out` of a bare repository in the state folder (not the repository's refs, which an agent's worktree shares), pushed to the remote's `refs/its/held-out`, which a clone doesn't fetch, laid out like `tests/acceptance/`. `add` stores the item's folder on disk (or the files named), pushes the ref, and takes the files off the disk (`--keep` leaves them, out of git); `get` writes them back to edit; `move` takes an item's committed folder off the integration branch into the store in one commit (it stays in history). `its land` and `its gate` run the stored tests of the items done on the merge, beside the folder's; `gate.acceptance_run: black-box` runs them from a folder outside the checked tree, so the branch's `conftest.py` and settings don't load with them |
| `its review [ID] [DIR] [--base REF] [--branch REF] [--json]` / `its review [ID] --reply FILE [--min-severity S] [--no-evidence]` / `its review --schema [--json]` | Print a prompt for a second agent: the item, the text of the requirements it satisfies, the gate's findings and the diff, without the author's own notes. The reviewer may read the repository and run its tests, and reports only problems in or caused by the change, in JSON with a severity per finding. A requirement it marks `not_met` and a `blocker` finding need a `repro` command; `--reply` runs each one in a throwaway worktree of the reviewed content, and one that doesn't fail there is downgraded (`not_met` to `cant_tell`, `blocker` to `major`). It exits 5 unless the reply approves with every requirement the item satisfies listed and met (one left out is `missing`) and nothing at or above `--min-severity` (default `major`); the outcome is approved, changes requested, or inconclusive (nothing shown wrong, nothing approved). It is recorded for exactly the content the prompt showed: `its land` refuses that content after changes requested, needs an approval when a review is required, and a later change makes the verdict stale. `--branch` reviews one of an adopted item's candidates, each of which keeps its own verdict. `its review T-2.1 \| claude -p > review.json && its review T-2.1 --reply review.json`. Run from `main`, it reviews the item's claim branch. Refuses (`nothing_to_review`) when the branch changes only the backlog |
| `its hooks [DIR] [--agent claude\|codex] [--json]` | Add an opt-in Stop hook (`.claude/settings.json`, `.codex/hooks.json`) that runs `its hook stop`: when an agent tries to finish, the done gate runs and a failure sends it back to work, once per turn. The hook finds the package from the session's `cwd`, so it works in a worktree. A blocked item lets it stop. The headless launch settings use `its hook stop --headless`, which runs `done --check` and never asks the agent to set the status, since `its done --result` does that |
| `its land [ID ...] [--dir DIR] [--no-verify] [--fetch] [--push] [--release] [--dry-run] [--accept-base] [--require-review] [--json]` | Merge finished claim branches into the integration branch one at a time, in backlog order, running Verify plus test and lint on each merged result in a throwaway worktree. Your checkout only fast-forwards to results that passed, so nothing in it is reset or deleted. A branch that fails the done gate, conflicts or fails a check isn't landed; the rest still land. Conflicts only in generated files (index, `backlog.json`) are regenerated. When `commands.acceptance` is set, it also runs the held-out acceptance tests, which `its start --worktree` leaves out of agents' worktrees. Each item's held-out tests go in `tests/acceptance/<ID>/` (files directly in `tests/acceptance/` hold for every item): a merged result runs those of the items done on it, so two items landing in parallel never fail on each other's tests. A held-out test that fails on the integration branch itself, before the merge, is `base_failing`, and the remaining items aren't tried. After the checks pass, land rewrites the landing item's `Verified` mark from the merged commit, and re-runs the Verify of every other done item whose files the merge changed, refreshing their marks too, so `its drift` stays quiet; a merge that breaks another item's Verify doesn't land. A changes-requested review of what would merge refuses it (`changes_requested`); `--require-review`, `gate.require_review: true` in the integration branch's `package.yaml`, or `Risk: high` on the item there, lands only what has an approving review of exactly that content (`not_reviewed`), and the merge commit records it (`Reviewed:`). An adopted claim (`its adopt`) has candidates instead of its own branch: land runs the whole done gate on each in turn, red on parent and the item's own held-out tests included, lands the first that passes with the item set done in the merge commit (`Adopted:`), and leaves the rest (`not_chosen`). The landed entry lists the candidates it tried (`tried`), so an item that landed from its second candidate exits 0. With two or more candidates, and on every landing when `gate.mutation` is `warn`, land checks the strength of the tests on the lines the branch changed and prints what they caught. `--release` removes each landed claim's worktree and branches, including its pushed branches on the remote (as `its release --remote` does); a worktree on another machine stays until `its release` runs there. It refuses while the integration branch has commits that `its` didn't record and that aren't on the remote (it asks the remote, not your local copy of it), since an agent's worktree shares that branch and it holds the gate's rules, and while the repository's git config names programs or remotes it hasn't seen (a filter, a merge driver, a credential helper, a remote URL), since git runs them on its own; `--accept-base` trusts them once you have looked. Red on parent runs on every branch it lands. Checks run with an allow-listed environment, so tokens in your shell don't reach the code under test, and are killed with everything they started after `gate.timeout` seconds. Exit 3 if nothing is ready, 7 if anything couldn't land |
| `its propose TITLE [--dir DIR] [--name N] [--satisfies IDS] [--depends-on IDS] [--milestone M] [--do ..] [--done-when ..] [--verify ..] [--touches ..] [--json]` | Write a new item to its own file in `planning/proposals/`, so two branches proposing items never conflict. `--verify` is written in backticks, so `its done` runs it, and so is each `--touches` path. `renumber` folds it in later |
| `its promote ID [DIR] [--force] [--allow-incomplete] [--no-commit] [--json]` | Accept a proposed item: renumber it if it's a placeholder, set it `todo` and commit what it changed in the planning folder (unless `--no-commit`); someone's uncommitted edits to other planning files stay out of the commit. Refuses an item with no Done when or Touches, since it can't be checked or run in parallel, unless `--allow-incomplete`. Shows the sizing warnings for the item it schedules |
| `its waive ID [DIR] [--test-changes] [--outside-touches] [--dependencies] --reason TEXT [--json]` | The lead lets one item through part of the gate: run it in the main checkout on the integration branch, where it commits a Waiver field on the item. `its done` and `its land` honour only a waiver there, so an agent's branch can't waive for itself; the waived findings are still reported, and the item's Override field records what was let through |
| `its block ID [DIR] --reason TEXT [--commit] [--json]` / `its unblock ID` | Set an item `blocked` with a reason, or back to `todo`. `--commit` commits the change (on a claim branch, that is how `its status` on `main` sees the block); `drop` and `set-status` take it too |
| `its drop ID [DIR] [--reason TEXT] [--json]` | Set an item `dropped`; a proposal's file is deleted instead |
| `its set-status ID STATUS [DIR] [--reason TEXT] [--json]` | Set a status directly, except `done`: only `its done` and `its land` mark an item done, after the gate |
| `its scaffold DIR [--out PARENT] [--github [OWNER/NAME]] [--no-git] [--force [--yes]] [--allow-unready] [--hooks] [--json]` | Build the repo from a package or an existing scaffolded repo. Its CI also runs `its validate`, `its link --check` and `its drift --check` (with full history), plus `its validate --trace` as a non-blocking step, using `its` pinned to the commit that scaffolded it (`its_source` in `package.yaml` overrides that); `--hooks` adds the Stop hooks. `--force` asks before deleting the target. Stacks: `python`, and `node` (also for `javascript`), whose tests run with `node --test` so the done gate reads their results as it reads pytest's; `generic` (with a warning) for anything else, gated on exit codes |

## Repository layout

```text
spec/PACKAGE_SPEC.md                    the planning package: files, manifest, backlog, IDs, profiles
spec/WORKFLOW_SPEC.md                   what `its` does with it: JSON and exit codes, parallel work, drift
prompts/stages/                         copy-paste prompts for Claude or ChatGPT
prompts/claude-skill/plan-project/      the same flow as a Claude skill
src/idea_to_scaffold/                   the `its` package; service.py has one function per command
src/idea_to_scaffold/cli/               the command line: parses arguments, renders what service.py returns
src/idea_to_scaffold/templates/package/ blank planning package
src/idea_to_scaffold/templates/stacks/  per-language repo skeletons (python, node, generic)
examples/streak/                        a sample chat export (Python)
examples/punchcard/                     a sample chat export (Node)
tests/                                  end-to-end tests
```

## Development

```bash
pip install -e '.[dev]'
ruff check src tests
pytest -n auto     # on every core (pytest-xdist); plain `pytest` works too, slower
```

CI runs lint, and the tests on Linux (Python 3.10 to 3.13), macOS (3.12) and Windows (3.10 and 3.12). `its` supports all three.

Error codes and exit codes live in `src/idea_to_scaffold/contract.py`. Add a new code there, then regenerate the
workflow spec's tables with `python -m idea_to_scaffold.contract spec/WORKFLOW_SPEC.md`; a test fails until the spec and the
registry match.

Adding a command: put what it does and how it exits in `src/idea_to_scaffold/service.py`, its options in
`cli/parser.py` (under one of the help groups) and its text in `cli/render.py`. `tests/test_structure.py` fails
if the command line does more than parse and render.

Adding a language: create `src/idea_to_scaffold/templates/stacks/<language>/` (see the README there).
