# Migrating a project scaffolded by an earlier `its`

A project keeps the rules it was scaffolded with. Newer checks come in at warn level until its `package.yaml` turns
them on, so upgrading `its` never starts refusing work by surprise. This page covers what to change by hand to get
the 0.9 beta's defaults.

Make every change below in the main checkout, on the integration branch. Agents' branches read the rules from
there.

## Before you start

1. Upgrade `its` (see the README's install section) and run `its --version`.
2. Move the pin in CI. Scaffolded workflows install `its` from the commit that scaffolded them. In both
   `.github/workflows/ci.yml` and `its-gate.yml`, replace the commit after `@` in
   `git+https://github.com/rhagan9202/idea-to-scaffold@...` with `v0.9.0b1`. Set `its_source` in `package.yaml` to
   the same value too, so the scratch scaffold below, and any later one, uses the same pin.
3. Run `its validate .` and `its link --check .`. Both should pass before you go on.

To see what a new scaffold of the same plan looks like, scaffold it into a scratch folder and compare:

```bash
its scaffold . --out /tmp/compare --no-git
diff -ru .github /tmp/compare/<slug>/.github
diff -u docs/planning/package.yaml /tmp/compare/<slug>/docs/planning/package.yaml
```

## From before phase 20: add the trusted gate

Projects scaffolded before phase 20 gate pull requests only with `ci.yml`. A pull request can rewrite that file.

1. **Add `its-gate.yml`.** Copy `.github/workflows/its-gate.yml` from the scratch scaffold above. Check that its
   `its_source` pin matches `ci.yml`.
2. **Make `ci.yml`'s gate advisory.** In its `gate` job, add `--stage changes` to the `its gate` command, and remove
   any step that fetches `refs/its/held-out`. The held-out tests now run only in `its-gate.yml`'s second job.
3. **Require both checks:** `its protect` (see [the trusted gate](trusted-gate.md#2-required-checks-its-protect)).
4. **Move the held-out tests into the store.** For each item that has a folder under `tests/acceptance/`, run:

   ```bash
   its heldout move T-2.1
   ```

   Each run makes one commit on the integration branch. The files stay on disk and are excluded from git, so you
   can keep editing them. They also stay in the git history, so an agent that digs through old commits can still
   find them. If that matters, rewrite the tests after the move. `its brief` refuses an item whose tests are still
   committed, until you move them.
5. **Optional: put the store in a repository of its own.** Agents that can read the repository can fetch the
   store's ref by name. [The trusted gate, part 3](trusted-gate.md#3-the-held-out-store) explains how to set
   `gate.acceptance_remote`, `ITS_HELD_OUT_REPO` and `ITS_HELD_OUT_TOKEN`.

## Optional: run the held-out tests as an oracle

New scaffolds run held-out tests as an oracle (`gate.acceptance_run: oracle`). The tests start the program through
`commands.entry` and never import its code. Code under test then can't rewrite their results, and the sandbox can
also hide the tests from it. Older projects run them in-tree, importing the code, and keep doing so until you
switch.

Switching means rewriting the held-out tests, so do it one item at a time:

1. Set `commands.entry` in `package.yaml` to the command that starts the program. The skeletons use
   `uv run python -m <module>` (Python) and `node .` (Node).
2. Set `commands.acceptance` to the oracle's runner. Python: `uv run --no-project --with pytest pytest -q {held_out}`.
   Node: `node --test "{held_out}/**/*.test.js"`.
3. Rewrite each held-out test to drive the program and check what it prints, writes and exits with, instead of
   importing modules. `its` writes a helper next to the tests when they run:

   ```python
   from its_oracle import run, observe
   done = run("add", "read")           # subprocess.CompletedProcess: .returncode, .stdout, .stderr
   assert done.returncode == 0
   assert observe("list", "--json") == [{"name": "read"}]   # stdout parsed as JSON
   ```

   Node tests import `run` and `observe` from `./its-oracle.mjs`. The
   [workflow spec](../spec/WORKFLOW_SPEC.md) has the details.
4. Set `gate.acceptance_run: oracle`, then run `its gate-audit` to confirm that the gate still refuses every seeded
   cheat.

`gate.acceptance_run: black-box` sits between the two modes. The tests still import the code, but they run from a
folder outside the checked tree, so the branch's `conftest.py` and pytest settings don't load with them. It needs no
rewrite.

## From before phase 21: the sandbox and `its protect`

You don't have to change anything. `gate.sandbox` defaults to `auto`, so on Linux, `its land` and `its gate` run
checks in the sandbox as soon as you upgrade. Two things can surface:

- **Tests that need the network fail.** Sandboxed checks have no network. Fix the test, or set
  `gate.sandbox_network: true`. Setup always has the network, so installing dependencies still works.
- **Checks that write to the lead's state folder or checkout fail.** The sandbox hides both. A check should only
  write inside the tree it runs in.

To make `its-gate.yml` match a new scaffold, copy the top-level `env: ITS_SANDBOX: require` and each job's "Allow
the sandbox" step from the scratch scaffold.

## From before phase 9: the newer gate checks

Projects scaffolded before phase 9 have no `gate:` block, so the newer checks only warn. To make them refuse, copy
`gate.checks` from the scratch scaffold's `package.yaml`. You can also turn them on one at a time, for example
`gate: {checks: {test_without_assertion: enforce}}`. Then run `its gate-audit` to see what the gate now refuses.
