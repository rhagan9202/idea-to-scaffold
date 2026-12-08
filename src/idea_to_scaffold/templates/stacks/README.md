# Stack skeletons

`its scaffold` copies `stacks/<stack.language>/` into the new repo (falling back to `generic/`), or `stacks/react/`
for `stack.language: typescript` with `stack.framework: react`.

- A package that declares `components` gets one of these skeletons per component, in the component's folder
  (without `.github/` and `.gitignore`), and `../workspace/` at the root: the workflows, a `.gitignore` for every
  stack, and a generated `pnpm-workspace.yaml` (`workspace.py`). A component's `slug` is `<slug>-<component>`.
  The root also gets `compose.yaml` (Postgres, and under the `e2e` profile the browser the end-to-end tests
  drive) and `containers/browser/`, the browser image's Dockerfile with Playwright pinned by a lockfile. The
  images and Playwright's version are in `containers.py`; the unit tests hold the lockfile to that version.
  The root gets `e2e/` too, the end-to-end tests' runner: Playwright at the same version, a lockfile and a config
  that takes its tests from the folder the gate names (`ITS_HELD_OUT`).
  A test there can import any package `e2e/package.json` installs (`@axe-core/playwright`, say): the gate has
  node look in `e2e/node_modules` for what it doesn't find from the tests' own folder. Write the tests as `.ts`
  or `.js` files with plain `import` lines.
- `${var}` placeholders are filled from `package.yaml`: `name`, `slug`, `summary`, `module` (slug with `_`),
  `runtime`, `runtime_nodot`, `cmd_setup`, `cmd_test`, `cmd_lint`, `cmd_run`.
- A path segment named `__module__` is renamed to the module name, and a trailing `.tmpl` is dropped
  (use it for files like `pyproject.toml` that tools would otherwise try to parse).
- `python/` ships `uv.lock.tmpl`, so `uv sync --locked` works on a fresh scaffold. Its only placeholder is the
  project's name. It is locked for Python 3.12 (`stacks.LOCK_RUNTIMES`): a scaffold with another `stack.runtime`
  gets no lockfile and a warning to run `uv lock`. When `pyproject.toml.tmpl`'s dependencies change, run `uv lock`
  in a scaffold and copy `uv.lock` back with the project's name replaced by `${slug}` (the unit tests hold the two
  to the same requirements).
- A component also gets a short `README.md`: the Python skeleton's `pyproject.toml` names one.
- Add a new stack by adding a folder here. A `stack.language` of `javascript` or `js` uses `node/`.
- `typescript/` is TypeScript on pnpm: Vitest (`pnpm test`), ESLint (`pnpm lint`) and `tsc --noEmit`
  (`pnpm typecheck`), with `pnpm-lock.yaml` shipped so `pnpm install --frozen-lockfile` works on a fresh scaffold.
  When `package.json.tmpl`'s dependencies change, regenerate the lockfile from a scaffold (`pnpm install`) and copy
  it back; the real-tools test (`tests/integration/stacks/`) fails while they disagree. A `stack.language` of `ts`
  uses it. Its held-out tests run from `vitest.acceptance.config.ts`.
- `react/` is the typescript skeleton with React, Vite (`pnpm dev`, `pnpm build`) and component tests: Vitest
  renders them into jsdom with Testing Library (`vitest.setup.ts` adds the DOM matchers and cleans up after each
  test), so they need no browser and no network. Its workflows and `.gitignore` are copies of `typescript/`'s, and
  the tools the two share are pinned alike (the unit tests hold both to that). It has its own `pnpm-lock.yaml`:
  regenerate it the same way.
- `node/` runs its tests with Node's built-in runner (`node --test`), whose results the done gate reads
  (`stacks.py`); keep the `test` script on it, or the gate has only the exit code to go on.
