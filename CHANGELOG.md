# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[PEP 440](https://peps.python.org/pep-0440/). Until 1.0, a minor version can change the gate's defaults. A project
keeps the rules it was scaffolded with until its `package.yaml` changes them ([migration](docs/migration.md)).

## Unreleased

### Gate

- A held-out Playwright test can now import the other packages installed beside the runner
  (`import { AxeBuilder } from "@axe-core/playwright"`). The tests run from a folder outside the tree, where node
  found only Playwright itself, so each spec had to load such a package through `createRequire`. The file the gate
  preloads into a Playwright check now has node look last in the `node_modules` of the folder the runner was
  started in ([#67](https://github.com/rhagan9202/idea-to-scaffold/issues/67)). No project file has to change.

- A table test in JavaScript or TypeScript (`it.each(rows)("title", fn)`, `test.for`, the tagged-template form)
  is now a test of its own. Before, only `it("title"` started a test, so a table test's assertions were counted
  under the test above it, and a branch that put new tests between the two was refused for `assertions_removed`
  in a test it hadn't touched ([#66](https://github.com/rhagan9202/idea-to-scaffold/issues/66)).

- A sandboxed check that fails with output that reads like a call to the network that found none now says why:
  its result has `no_network: true` and a last line that names the sandbox and `gate.sandbox_network`. Before, a
  Verify that built a container image passed `its done` and failed `its gate` with only Docker's own error to go
  on ([#65](https://github.com/rhagan9202/idea-to-scaffold/issues/65)). The planning prompt now tells a plan that
  Verify runs with no network.

- `services_changed` now protects only what the gate's containers are made from: the compose file, and the build
  folders of the services `gate.services.start` names and of the services those depend on, link to or extend.
  Before, every folder any service in the file built from was protected, so a compose file that also described the
  app made every change to the app's code a refused change
  ([#64](https://github.com/rhagan9202/idea-to-scaffold/issues/64)).

### Install and upgrade

- `its upgrade` moves an install to the newest release tag with the installer it came from (`uv tool`, `pipx` or
  `pip`); `--check` only reports, `--to TAG` names the release, `--pre` counts pre-releases. The documented
  install is now one command, `uv tool install "git+https://github.com/rhagan9202/idea-to-scaffold@TAG"`.
- The pin a new scaffold's CI installs `its` from (the commit a tag named, a release's tag, or a clean pushed
  checkout's HEAD) is now its own module, `pin.py`, tested on its own and end to end. One fix on the way: an
  install whose version isn't a release (`1.0.post1`, say) no longer pins a tag that doesn't exist.

### Components

- `package.yaml` can declare `components`: the parts of a repository that are built and checked on their own, each
  with a folder, a language (`python` or `typescript`) and its own commands (`setup`, `test`, `lint`, `typecheck`,
  `acceptance`). `its validate` fails on one that isn't well formed, and on two that share a folder
  ([package spec, section 3](spec/PACKAGE_SPEC.md)).
- A backlog item names the components it belongs to (`- **Components:** web, api`). When `package.yaml` declares
  components, `its validate` fails on an open item that names none and on a name that isn't declared. `its show`
  and the other JSON outputs of an item carry `components`.
- Changed paths can be sorted into the components they touch (`components.touched`): the groundwork for a gate
  that runs only those components' checks. No command uses it yet.
- The rule for which components' checks a change runs (`components.select`, `component_checks`): the ones it
  touches; none for a change to `docs/` or Markdown alone; all of them for any other file outside the components.
- `its done`, `its land` and `its gate` run the checks of the components a branch touches, each in its component's
  folder (`web:test`, `api:lint`), after that component's `setup`. `its gate` says which components ran and why,
  and its JSON carries `components`.
- Red on parent runs a component's new or changed tests with that component's `test` command, in its folder, when
  the item has no Verify command. Its result lists each run (`runs`) and any changed test no command runs
  (`not_run`).
- The test-strength check tries each change to a component's code against that component's `test` command, in its
  folder, when the item has no Verify command. Code no command tests isn't tried and is named in `not_run`.
- The planning prompts ask, at the architecture stage, whether the repository is one program or several, write
  `components` into `package.yaml`, and give every backlog item a `Components` line, so a plan with components
  passes `its import`. The backlog templates state the rule.
- A `typescript` stack (`its new --stack typescript`, or `stack.language: typescript` or `ts`): `its scaffold`
  writes a TypeScript skeleton on pnpm with Vitest, ESLint, a strict `tsconfig.json` and a committed
  `pnpm-lock.yaml`. Its commands are `pnpm install --frozen-lockfile`, `pnpm test`, `pnpm typecheck && pnpm lint`,
  and `pnpm exec vitest run --config vitest.acceptance.config.ts` for the held-out tests.
- The gate reads Vitest's results as it reads pytest's and `node --test`'s. A check whose command runs Vitest
  (directly, or through the package.json script it names) writes a JUnit report beside Vitest's usual output, so
  the report checks apply: a passing run with no report, a run where no test ran, a test that fails on the parent
  too, and held-out tests of items that aren't done yet left out. A test file that doesn't load counts as an
  error, not a failure. A project's own `reporters` and `outputFile` settings don't take the report away.
- The tamper checks cover the TypeScript stack's settings. A change to Vitest's or Playwright's settings is
  `test_config_changed`, now including `vitest.*.config.*` (the skeleton's `vitest.acceptance.config.ts` among
  them), `vitest.workspace.*`, `vite.config.*`, a `vitest.setup.*` file and a Playwright global setup. A change to
  ESLint's settings, to `tsconfig.json` (or `tsconfig.*.json`, `jsconfig.json`), or to the `lint` or `typecheck`
  script in `package.json` is a new finding, `lint_config_changed`. It warns first, is waived with
  `its waive --test-changes`, and a new scaffold enforces it, except on the Node stack, whose first items write
  the lint script. Each of these files is also looked for among the files git ignores. Source that imports
  `vitest` or `@playwright/test` outside a test file, reads `import.meta.vitest`, or assigns to what a test
  imported from them is `runner_tampering`.
- A `react` skeleton (`its new --stack react`, or `stack.language: typescript` with `stack.framework: react`):
  the TypeScript skeleton with React, Vite and a component test. Component tests render into jsdom with Testing
  Library, inside the test process, so the gate runs them in its sandbox with no browser and no network, reads
  their results from Vitest's report, and applies the tamper checks to `.tsx` tests. The commands are the
  TypeScript stack's.
- `its scaffold` lays out a package that declares components as one repository: each component gets the skeleton
  of its language in its own folder, with its own lockfile, and the root gets the workflows (Node with pnpm and
  Python with uv), a `.gitignore` and, for the TypeScript components, a `pnpm-workspace.yaml` that keeps one
  lockfile per component. A component can name its `framework`; `react` on a `typescript` component chooses the
  React skeleton. A components package no longer gets a skeleton at its root, and its held-out tests aren't set
  up as an oracle, since there is no one program to drive.
- The Python skeleton ships its `uv.lock`, at the root and in a python component, so `uv sync --locked` works on
  a fresh scaffold and every lockfile is committed from the first commit. It is locked for Python 3.12: a scaffold
  with another `stack.runtime` gets no lockfile and a warning to run `uv lock`. Each component also gets a short
  `README.md`, which the Python skeleton's build needs.
- The commands blocks `its link` writes cover components. CI runs each component's setup, lint, typecheck and
  test in its folder, as named steps, and `AGENTS.md` and `HANDOFF.md` list each component's commands under its
  name and folder. A component's held-out command is in neither. One fix on the way: a command YAML would read as
  something other than text (`0`, `yes`, a date) is now quoted in the CI workflow.
- `its start --worktree` sets up the components an item names: after the package's own setup, each component's
  `setup` runs in its folder. The result lists every step (`setup.steps`), a failed one is reported without
  stopping the rest, and the lockfiles they write are let through by the gate as before.
- `its new --stack fullstack` starts a plan for a web front end and an API in one repository: `package.yaml`
  declares a `web` component (TypeScript, React) in `apps/web` and an `api` component (Python) in `apps/api`, each
  with its skeleton's commands, and every item of the blank backlog names both. A scaffold of such a plan is
  checked end to end with the real tools: an item that changes both components goes through `its start`,
  `its done` and `its land`. In a package with components, `AGENTS.md` and `HANDOFF.md` no longer list a
  top-level command that is `true`.
- A scaffold with components gets `compose.yaml`: Postgres, and under the `e2e` profile a browser for
  end-to-end tests (Playwright's server in Playwright's image of the browsers). Both images are pinned to a
  version and its digest, Playwright itself is installed from a lockfile, each service has a health check, and
  the ports are open to the local machine only. `docker compose up -d --wait` starts the database.
- `package.yaml` can name the containers a gate run starts: `gate.services`, with the compose file and the
  services to start. `its validate` fails on one that isn't well formed. The module that starts them
  (`services.py`) brings them up under a project name of the run's own, waits until each is healthy, reads the
  ports they publish and removes them afterwards, volumes included. A start that fails says why: Docker not
  installed, Docker not running, no Compose, an unknown service, a service that never gets healthy.
- `its done`, `its land` and `its gate` start the containers `gate.services` names before their checks and remove
  them afterwards, whether the checks pass, fail or break. Each check is told where they are (`DB_HOST` and
  `DB_PORT` for a service named `db`). When they don't start, the gate fails with a check named `services` that
  says why, and runs no other check: Docker missing is a failure, never a skip. A branch that changes the compose
  file, or a file in a folder it builds an image from, is refused before any container starts
  (`services_changed`, waived with `its waive --test-changes`). Containers Docker couldn't remove are a warning
  that gives the command to remove them.
- The held-out tests of a repository with components are end-to-end tests that Playwright runs. A new scaffold has
  the runner in `e2e/` (Playwright pinned to the browser image's version, with a lockfile), and `its new --stack
  fullstack` sets `commands.setup` to install it and `commands.acceptance` to run it. The gate copies the tests
  from the held-out store to a folder outside the checked tree (`gate.acceptance_run: black-box`) and names it in
  `ITS_HELD_OUT`, which the runner's config reads.
- The gate reads Playwright's results. A check that runs `playwright test` is asked for a JUnit report beside its
  usual output (as pytest, `node --test` and Vitest are), so a failing end-to-end run names each failing test and
  the item whose held-out test it is (`tests/acceptance/T-1.1/streak.spec.ts > the page says it works`) to the
  lead, and `its gate` in CI shows the counts and no more. A run that exits 0 over failed tests, or writes no
  report, is refused as with the other runners. A test file that can't be loaded fails the run with no test
  counted: Playwright runs none of them.
- On Windows the app's launcher no longer ends with an error of its own when a program that is still ending holds
  its log open: the folder is left behind and the tests' exit code stands.
- `gate.services.acceptance` names the services of `start` that only the held-out tests use, such as the browser
  they drive. A run that runs no held-out test doesn't start them: `its done` never does, and `its land` and
  `its gate` only when an item has held-out tests to run. An agent's machine then needs no browser image to finish
  an item, and `its done` doesn't spend a build on one. `its scaffold` writes `acceptance: [browser]` for a
  repository of components; without the setting every run starts every service, as before. `its validate` fails on
  a name that isn't one of `start`.
- A branch that changes a done item's files checks that item again. `its done` and `its verify` run the Verify of
  every other done item whose Touches cover a file the branch changed, after the item's own checks, and refresh
  those items' `Verified` marks, as `its land` already did on the merge. One that fails refuses the item: the
  branch broke work that was done. `its gate` runs them too, so the mark is never taken on trust, and the gate lets
  a branch change that one field of another done item. Before, a pull request for a later item that edited an
  earlier item's file failed `its drift --check` although every check passed, and `its verify` of the earlier item
  refused on the branch.
- One gate run has a time limit: `gate.time_limit`, in seconds, covers the containers, setup, every check, red on
  parent and the test-strength check together (`gate.timeout` is still one check's limit). Each step gets what is
  left, so a check that is still running when the time is gone is stopped and says it was the run's limit; a run
  that is out of time between steps fails with a check named `time_limit` that names what didn't run and where the
  time went (`lint, acceptance didn't run. Where the time went: test 745 s, services 95 s, setup 61 s`). `its
  scaffold` writes 900 (15 minutes); a package without the setting has no limit, and `its validate` fails on one
  that isn't a number of seconds above 0. Every gate run now reports its time: `timing` in the JSON of `its gate`
  and of a landed item (the limit, the run's seconds and each step's), `seconds` on each check, and a `time:` line
  in what `its gate` prints. In CI a held-out check that was stopped now says which limit stopped it; before, it
  read as failing tests. When `its land` has a check stopped by the run's limit it doesn't run that check again on
  the integration branch, and the checks land runs after the item's own (re-verifying other done items) are not
  counted in the limit.
- The gate starts the app for the held-out tests: `gate.app` names its programs (the API and the web app), each
  with the command that starts it, the folder it runs in and the address that answers once it is ready
  (`web: {command: "pnpm exec vite --port 5173 --strictPort", folder: apps/web, ready: "http://127.0.0.1:5173/"}`).
  For the `acceptance` check, and no other, the gate starts them in the order written, in the check's sandbox,
  waits for each to answer (60 seconds unless `wait` says otherwise), runs the tests and stops them. A program
  that ends or never answers fails the check before any test runs (`app_not_ready`), with the end of what it
  printed; in CI that output is hidden with the tests' own. Sandboxed, the programs can't read the held-out
  tests. `its validate` fails on an app that isn't well formed.
- A new scaffold of a repository with components runs its end-to-end tests against the running web app. Its
  `gate.app` starts the React component with Vite on `127.0.0.1:5173` (the API's line is there as a comment, for
  when it serves HTTP), `gate.services` starts the `browser` container beside `db`, and `e2e/playwright.config.ts`
  opens pages at that address (`baseURL`). The browser is in a container and the app is not: its requests to this
  machine come back through the tests' own connection (`exposeNetwork`), so the app, in the check's sandbox,
  needs no port open to the container. The component a program of the app runs in is set up before the held-out
  tests even when the change didn't touch it.
- A program the gate stops is given two seconds to finish after it is asked, whatever became of its shell: a dev
  server removes its lock and closes its port before the next run starts.
- A new scaffold of a repository with components sets `gate.services` to start the `db` of the `compose.yaml` it
  writes, so its gate runs every check beside a database of its own from the first item on, and needs Docker
  running. A commented `migrate` line shows where the migration command goes once the api has one.
- Each gate run starts with an empty, migrated database. Its containers and volumes are its own and are removed
  afterwards, so the database is always empty when it starts; `gate.services.migrate` names the command that
  brings it to the schema (`migrate: "uv run alembic upgrade head"`, or `{command: ..., folder: apps/api}`). The
  gate runs it once the containers are healthy, as the first check, named `migrate`. If it fails, the gate fails
  and no other check runs. The component whose folder it runs in is set up first, even when the change touches
  another component. `its land` migrates again when it re-runs a failing check on the integration branch.
- A sandboxed check reaches the gate's containers and nothing else on the network. The ports they publish answer
  on loopback inside the sandbox, at the address the check was given, through a relay (`relay.py`) that carries
  only those ports; every other address is as unreachable as before. If the relay can't start, the check fails
  (exit 125) instead of running without its database.
- `its brief` lists the checks of the components an item names, with the folder each runs in, and says that a
  change elsewhere runs more.

### Development

- A testing standard for every change to `its` ([testing](docs/testing.md)): unit and integration test layers
  (`tests/unit/`, `tests/integration/`), Hypothesis property tests, `mypy --strict` for new modules, and a CI job
  that holds the lines a pull request changed to 95% statement and branch coverage and mutation-tests them with the
  gate's own mutator (`tools/its_quality`).
- On Windows, a write to `BACKLOG.md` or its mirror that meets a reader holding the file open is tried again for
  up to a second, as status writes already were, instead of failing with a permission error.

## [0.9.0b1] - unreleased

The first beta, and the start of the feature freeze. Until 1.0, changes are limited to bug fixes, documentation and
release work. Each section below covers one area of the work done before the beta.

### Plan and scaffold

- Chat-export import (`its import`), lite and full planning profiles (`its new`), validation (`its validate`,
  `--trace`, `--sizing`) and cross-linking with nav blocks and a generated index (`its link`).
- Scaffolds for the `python` and `node` stacks (plus `generic`), with adapters for Codex, Claude Code, Copilot and
  Cursor, `HANDOFF.md`, CI, and `--github` to create the repository and protect it.

### Work the backlog

- One backlog, driven by `its next`, `start`, `show`, `done`, `block`, `drop`, `propose`, `promote` and `renumber`,
  with JSON output on every command and a versioned contract of error and exit codes.
- Parallel work: branch claims and worktrees, overlap checks from Touches, `its claims`, `its status` (the lead's
  inbox, with `--watch`), and `its land`, which merges each finished branch and tests the merged result.
- Vendor agents: `its brief` (with `--github` and `--retry`), `its adopt` with up to three candidates per item, and
  `its gate` for any branch or pull request.
- Headless launchers for `claude -p` and `codex exec`, `its done --result`, Stop hooks, a run ledger and
  `its stats`.
- `its review` for a second agent's review, with repro commands checked in a throwaway worktree.
- `its drift` and `its verify`, which keep done items honest when their files change later.

### The done gate

- One gate pipeline shared by `done`, `land` and `gate`. It runs scope and tamper checks: deleted or weakened tests,
  skips, test-config changes, agent-config changes and plan edits. It reads pytest and `node --test` reports, runs
  red on parent, and adds lead-only waivers.
- Held-out acceptance tests: per-item folders, a held-out store in `refs/its/held-out` that clones don't fetch,
  black-box and oracle runs, and test-strength checks (mutation) on the lines a branch changed.
- `its gate-audit`, which seeds known cheats and reports which ones the gate refuses.
- The trusted gate: `its-gate.yml` on `pull_request_target`, with two jobs, and `its protect` to make both required
  checks ([guide](docs/trusted-gate.md)).
- A sandbox for checks on Linux. It cuts off the network, gives each check its own process space, hides the lead's
  folders and runs without privileges (`gate.sandbox`).

### Fixed in the beta review

- A branch that removes its own item from the backlog is refused (`item_changed`).
- A field written onto an item's Status line, such as `Satisfies` or `Done when`, is compared like any other.
- pytest settings in `pyproject.toml` are read as TOML. Section headers with spaces, quotes or a trailing comment
  are recognised in every pytest config file.
- A check that rewrites a committed file under a folder named `build/`, `dist/`, `env/` or similar is caught.
- `its start --worktree` hides the held-out tests when the package is in a subfolder of the repository.
- A setup step that fails while land re-checks the integration branch no longer reads as "main itself fails", and
  no longer skips every other claim.
- `its heldout move` records its commit as trusted, so the next `its land` doesn't refuse the integration branch.
- In CI, test-report findings name held-out tests only by count.
- The black-box folder takes the store's copy of a test over the committed one, as the tree does.
- A worktree whose held-out tests can't be hidden is released instead of left claimed.
- `its scaffold` turns on oracle mode only when it could set `commands.entry`.
- The land ledger records the commit the merge was checked on.
- `its land --dry-run` names one candidate of an adopted item as the one that would land.
- Text output no longer crashes when the commit that resolves conflicts in generated files fails.

[0.9.0b1]: https://github.com/rhagan9202/idea-to-scaffold/releases/tag/v0.9.0b1
