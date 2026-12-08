# Setting up the trusted gate

`its land` gates everything it merges. A pull request that someone, or an agent, merges on GitHub never goes
through `its land`, though. The trusted gate is what checks those merges. It has three parts, and each one needs a
step from the lead:

1. **`its-gate.yml`**, the workflow that runs the gate on every pull request.
2. **Required checks**, so GitHub won't merge a pull request until that workflow passes.
3. **The held-out store**, so the held-out tests are out of the agents' reach and the workflow can still fetch them.

Projects scaffolded before phase 20 have none of this. [Migration](migration.md) covers how to add it.

## 1. The workflow

`its scaffold` writes `.github/workflows/its-gate.yml`. It runs on `pull_request_target`, so GitHub runs the copy
on the base branch, never the copy in the pull request. `its gate` reads its rules from the base branch too. A pull
request can't switch the gate off by editing either one.

The workflow has two jobs. Each runs `its gate` on the pull request's head commit:

| Job | What it runs | What it can reach |
| --- | --- | --- |
| `its gate: changes` | Everything except the held-out tests: scope and tamper checks, Verify, test, lint, red on parent | A read-only token. No secrets, no held-out tests. |
| `its gate: held-out` | The held-out tests only. It starts only after the first job passes. | One step fetches the held-out store, with a token that only that step gets. |

Both jobs set `ITS_SANDBOX: require`. If the sandbox doesn't work on the runner, every check fails instead of
running unsandboxed. GitHub's Ubuntu 24.04 runners block unprivileged user namespaces, so each job runs
`sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` first.

Each pull request must name its item, so the gate knows which item to check. Use one of these:

- the branch name, for example `its/T-2.1-store` or `claude/T-2.1-fix`;
- `[T-2.1]` in the title;
- `[T-2.1]` in a commit message.

A pull request that names no item fails (`--require-item`).

`ci.yml` keeps a `gate` job of its own. It runs on the pull request's own copy of the workflow, which the pull
request can rewrite, so treat its result as an early, advisory signal.

## 2. Required checks: `its protect`

Without required checks, a passing gate is only advice: GitHub lets anyone merge past a red check. Run this once
in the main checkout:

```bash
gh auth login        # as someone with admin rights on the repository
its protect          # or: its protect --repo OWNER/NAME --branch main
its protect --dry-run --json   # see what it would set, without changing anything
```

`its protect` makes `its gate: changes` and `its gate: held-out` required checks on the integration branch. It ties
each one to the GitHub Actions app, so a commit status with the same name, or another app's check, can't stand in
for them. It changes nothing else:

- A branch that already has protection keeps its other required checks, reviews, restrictions and settings.
- A branch with no protection gets protection with only these two checks.

`its scaffold --github` runs `its protect` on the repository it creates. If that fails, it only prints a warning.

**What it needs:**

- **Admin rights on the repository.** GitHub answers 403 or 404 without them. `gh auth status` shows who `gh` is
  signed in as.
- **A public repository, or a paid plan for a private one.** GitHub offers branch protection on private
  repositories only on Pro, Team and Enterprise plans. `its protect` passes on GitHub's refusal and says what to
  change.

To check the result, open **Settings → Branches** on GitHub, or run
`gh api repos/OWNER/NAME/branches/main/protection/required_status_checks`.

## 3. The held-out store

Every vendor agent (Copilot, Claude, Codex) clones the whole repository. Held-out tests committed under
`tests/acceptance/` would end up in its checkout. The store keeps them somewhere else.

```bash
its heldout add T-2.1        # store tests/acceptance/T-2.1/ in refs/its/held-out and push the ref
its heldout move T-2.1       # or move a folder that is already committed, in one commit
its heldout list --fetch     # what the store holds
its heldout get T-2.1        # write the files back to disk, to edit them
```

Clones don't fetch the ref, but an agent that can read the repository can still fetch it by name. To keep the tests
from an agent completely, put the store in a repository the agents can't read:

1. Create a private repository that only the lead can read, for example `OWNER/NAME-held-out`.
2. Set `gate.acceptance_remote` to its URL in `docs/planning/package.yaml` on the integration branch. `its heldout`
   then pushes there, and `its land` fetches from there.
3. In the main repository's **Settings → Secrets and variables → Actions**:
   - add a variable `ITS_HELD_OUT_REPO` set to `OWNER/NAME-held-out`;
   - add a secret `ITS_HELD_OUT_TOKEN` holding a fine-grained token that can only read that repository's contents.

`its-gate.yml` reads both of these. Only the step that fetches the store gets the token. Without the variable and
the secret, the job reads the store from the main repository with its own read-only token.

`its brief` refuses an item whose held-out tests are still committed (`held_out_in_clone`) until you move them.
`gate.acceptance_source: folder` allows the committed folder, for a project whose agents never clone.

## What the logs show

The agent that pushed a pull request can read the CI log, so the gate never prints a failed held-out test there.
It shows only how many tests failed and which items they belong to, never their names or output. To see them in
full, run this on your own machine:

```bash
its gate origin/claude/T-2.1-fix --show-held-out
```

## What the sandbox covers

The sandbox runs on Linux only. It needs util-linux's `unshare` and `setpriv`, and a kernel that allows
unprivileged user namespaces. Each check in `its land`, `its gate` and `its done --clean` then runs:

- with no network (`gate.sandbox_network: true` allows it; setup always has the network). A check that needs the
  network, such as one that builds a container image or installs a package, fails here whatever it does elsewhere.
  When its output reads like a failed network call, the result says that the sandbox has no network
  (`no_network`). Plain `its done` runs checks where the agent works, with the network, so run
  `its done --clean` to see what the gate will see;
- in a process space of its own, so it can't see other processes and nothing it starts outlives it;
- with the state folder, the held-out store and the lead's checkout hidden. Only the held-out check sees the
  held-out tests.
- as an ordinary user with `no_new_privs`, so it can't unmount what hides a folder or get root back.

In an oracle run (`gate.acceptance_run: oracle`, which new scaffolds set), the program under test also can't read
the held-out tests or the report the test runner writes.

There are limits. The sandbox can't stop a check from reading files your user can read outside the hidden folders.
In an in-tree or black-box run, the code under test shares a process with the test runner, so it can still rewrite
that run's results. Only oracle runs keep the program out of the process that judges it.

`gate.sandbox` sets the mode:

| Mode | What it does |
| --- | --- |
| `auto` (default) | Runs checks sandboxed where that works, and without the sandbox elsewhere. The result says `sandbox: unavailable` when it didn't run. |
| `require` | Fails a check that can't run sandboxed. `ITS_SANDBOX=require` in the environment does the same, and `its-gate.yml` sets it. |
| `off` | Never uses the sandbox. |

## Checklist

- [ ] `its-gate.yml` is on the integration branch.
- [ ] `its protect` ran, and both checks show as required under **Settings → Branches**.
- [ ] Every item with held-out tests has them in the store (`its heldout list`), and nothing is left under
      `tests/acceptance/` in git (`git ls-files tests/acceptance`).
- [ ] For agents that must never see the tests: `gate.acceptance_remote` is set, along with the
      `ITS_HELD_OUT_REPO` variable and the `ITS_HELD_OUT_TOKEN` secret.
- [ ] A test pull request that breaks a held-out test fails `its gate: held-out`, and GitHub won't merge it.
