# Support matrix

What the 0.9 beta runs on, and what changes from one platform to another.

## `its` itself

| | Supported | Tested in CI |
| --- | --- | --- |
| Python | 3.10, 3.11, 3.12, 3.13 | All four on Linux; 3.12 on macOS; 3.10 and 3.12 on Windows |
| Linux | Yes | Ubuntu (GitHub's `ubuntu-latest`) |
| macOS | Yes | `macos-latest` |
| Windows | Yes | `windows-latest`. `its start` also writes `.ps1` and `.cmd` launchers. |
| git | 2.38 or newer recommended | Older versions work, but `its claims` and `its status` can't preview conflicts (they need `git merge-tree --write-tree`). `its land` still detects them when it merges. |
| `gh` (GitHub CLI) | Only for `its protect`, `its brief --github` and `its scaffold --github` | |

The only runtime dependency is PyYAML.

## Stacks a scaffold can generate

| Stack | Tests | How the gate reads results | Held-out tests by default |
| --- | --- | --- | --- |
| `python` | pytest, run with `uv` | pytest's JUnit report | Oracle (`uv run python -m <module>`) |
| `node` (also `javascript`) | `node --test`; CI uses Node 22 | `node --test`'s JUnit reporter | Oracle (`node .`) |
| `typescript` (also `ts`) | Vitest, run with pnpm; CI uses Node 22 | Vitest's JUnit reporter | In-tree |
| `react` (`typescript` with `stack.framework: react`) | Vitest with jsdom and Testing Library, run with pnpm; no browser | Vitest's JUnit reporter | In-tree |
| components (`its new --stack fullstack`: a React app and a Python API) | Each component's own, as above; end-to-end tests with Playwright in `e2e/` | Each runner's JUnit report, Playwright's included | Black-box, against the app the gate starts (`gate.app`) |
| `generic` | Whatever `commands.test` runs | Exit codes only, so the report-based checks don't apply | In-tree |

## The sandbox, platform by platform

The sandbox is the part of the gate that differs most between platforms (see
[the trusted gate](trusted-gate.md#what-the-sandbox-covers)).

| Platform | Checks run sandboxed? | What to do |
| --- | --- | --- |
| Linux with util-linux and unprivileged user namespaces | Yes (`sandbox: on`) | Nothing. |
| Ubuntu 24.04, and GitHub's runners | Only once namespaces are allowed | `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`. `its-gate.yml` already runs this. |
| Linux containers that refuse user namespaces | No (`sandbox: unavailable`) | Run with `--privileged`, or allow user namespaces. With `gate.sandbox: require`, checks fail here. |
| macOS, Windows | No (`sandbox: unavailable`) | Run the trusted gate in CI on Linux, as `its-gate.yml` does. `gate.sandbox: require` fails checks here. |

Everything outside the sandbox works the same on all three platforms: the scope and tamper checks, the test-report
checks, red on parent, mutation, the held-out store and oracle runs. Without the sandbox, a check can still see
other processes, use the network and read the lead's state folder. `its land` on a Mac is therefore weaker than the
same land on Linux. The trusted gate in CI is the one that counts.

## Agents

`its` launches no agent itself. It writes the brief, the launcher scripts and the hooks, and it gates whatever
comes back.

| Agent surface | How it fits in |
| --- | --- |
| Claude Code (local, `claude -p`) | `its start --worktree` prints the command and writes a launcher with the Stop hook and a budget. |
| Codex CLI (`codex exec`) | The same, with `--sandbox workspace-write --output-schema`. |
| Copilot, Claude or Codex assigned to a GitHub issue | `its brief --github` writes the issue; `its adopt` claims the branch the agent pushes; `its-gate.yml` gates its pull request. |
| Cursor and others that push branches | `its adopt BRANCH ID`, then `its land`. |
