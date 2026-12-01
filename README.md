# idea-to-scaffold

`its` turns an idea into a repository that coding agents can work on, and then makes sure the work they hand back
does what the plan says. You stay the lead. The agents can be Claude Code, Codex, Copilot, Cursor, or several at
once.

1. **Plan** the project in a chat with Claude or ChatGPT, using the bundled prompts.
2. **Scaffold** a repository from the plan. You get docs, a backlog, agent instructions for every tool, CI and a
   trusted gate.
3. **Work the backlog.** Agents take items, and `its` checks each finished item before it merges: its tests, its
   scope, and held-out tests the agent never sees.

> **Status: beta (0.9.0b1).** Features are frozen until 1.0. See the [changelog](CHANGELOG.md), the
> [support matrix](docs/support.md) and the [known issues](RELEASING.md#known-issues-in-090b1).

## Install

```bash
uv tool install "git+https://github.com/rhagan9202/idea-to-scaffold@v0.9.0b1"   # Python 3.10+
its --version
```

`pipx install` and `pip install` take the same `git+https://...@TAG` argument. To move to the newest release later:

```bash
its upgrade            # runs the installer you used (uv tool, pipx or pip) on the newest release tag
its upgrade --check    # only says what it would install
```

Or run it without installing: `uvx --from "git+https://github.com/rhagan9202/idea-to-scaffold@v0.9.0b1" its ...`.

## From idea to repository

```bash
# 1. Plan: paste prompts/stages/00-primer.md, then 01 … 08, into a chat. Save the result as my-idea.md.
#    (Or build the Claude skill: python scripts/build_skill.py -> dist/plan-project.zip)
its import my-idea.md --into my-idea-plan/     # the chat, as a planning package
its validate my-idea-plan/                     # what's missing before you scaffold

# 2. Scaffold: a git repository with a first commit
its scaffold my-idea-plan/ --out ~/code --github   # --github: also create a private GitHub repo and push it
```

Open `HANDOFF.md` in the new repository. It has a kick-off prompt for each agent. To try `its` without a plan of
your own, use a bundled example: `its import examples/streak/chat-export.md --into /tmp/streak-plan`.

## The two loops

**The agent's loop** is four commands, and `AGENTS.md` teaches them to every agent:

```bash
its next                 # the next ready item
its start T-2.1          # claim it (add --worktree to work alongside other agents)
its show FR-003          # what a requirement or item says, and where it is used
its done T-2.1           # run its checks and the gate; it's done only if they pass
```

**Your loop, as the lead**, runs on main:

```bash
its status               # your inbox: blocked, ready to land, running, stale
its land --push --release    # merge each finished item and test the merged result; the rest wait
its brief T-2.1 --github # or hand an item to a vendor agent as a GitHub issue
its adopt claude/fix-store T-2.1   # and claim the branch it pushes, so land gates it too
```

Agents never edit the plan. When something is unclear, they ask with `its block T-2.1 --reason "..."`, and you
answer by changing the plan on main.

## The gate

Every finished item goes through the same done gate, whether `its done`, `its land` or CI runs it. The gate refuses
these:

- deleted or weakened tests, and new skips;
- changes to test settings or agent settings;
- edits to the plan, and changes outside the item's Touches;
- tests that already pass without the change (red on parent);
- test runs whose report contradicts their exit code.

On top of that, it runs **held-out tests**: acceptance tests that you write and the agents never see. New projects
run them as an oracle, which drives the program from outside its code. On Linux, every check runs in a sandbox with
no network, no other processes and none of your files.

A pull request merged on GitHub skips `its land`, so scaffolded projects also get **`its-gate.yml`**: the gate in
CI, run from the base branch, where a pull request can't change it. Make its two jobs required checks with
`its protect`. **[Set up the trusted gate](docs/trusted-gate.md)** covers this and the held-out store.

`its gate-audit` measures the gate itself. It applies known cheats one at a time and reports any the gate misses.

## Documentation

| | |
| --- | --- |
| [Reference](docs/reference.md) | Every command and option, parallel work, vendor agents, how the docs stay linked |
| [The trusted gate](docs/trusted-gate.md) | `its-gate.yml`, `its protect`, the held-out store, the sandbox |
| [Migration](docs/migration.md) | Bringing a project scaffolded by an earlier `its` up to date |
| [Support matrix](docs/support.md) | Python versions, operating systems, stacks, where the sandbox runs |
| [Package spec](spec/PACKAGE_SPEC.md) | The planning package: files, `package.yaml`, the backlog, IDs |
| [Workflow spec](spec/WORKFLOW_SPEC.md) | What `its` does with it: JSON output, exit codes, parallel work, drift |
| [Changelog](CHANGELOG.md) and [releasing](RELEASING.md) | What changed, how releases are cut, the beta exit criteria |

## Repository layout

```text
spec/                                   the package and workflow specs
docs/                                   reference and guides
prompts/stages/                         copy-paste planning prompts for Claude or ChatGPT
prompts/claude-skill/plan-project/      the same flow as a Claude skill
src/idea_to_scaffold/                   the `its` package; service.py has one function per command
src/idea_to_scaffold/cli/               the command line: parses arguments, renders what service.py returns
src/idea_to_scaffold/templates/         the blank planning package and the per-language repo skeletons
examples/                               sample chat exports: streak (Python), punchcard (Node)
tests/                                  end-to-end tests
```

## Development

```bash
pip install -e '.[dev]'
ruff check src tests
pytest -n auto     # on every core (pytest-xdist); plain `pytest` works too, slower
```

CI runs lint, then the tests on Linux (Python 3.10 to 3.13), macOS (3.12) and Windows (3.10 and 3.12).

- **Error and exit codes** live in `src/idea_to_scaffold/contract.py`. After adding a code there, regenerate the
  workflow spec's tables with `python -m idea_to_scaffold.contract spec/WORKFLOW_SPEC.md`. A test fails until the
  spec and the registry match.
- **A new command** needs three parts: what it does and how it exits in `src/idea_to_scaffold/service.py`, its
  options in `cli/parser.py` (under one of the help groups), and its text in `cli/render.py`.
  `tests/test_structure.py` fails if the command line does more than parse and render.
- **A new language** needs a folder at `src/idea_to_scaffold/templates/stacks/<language>/`. See the README there.
- **Releases** are cut from a tag; see [RELEASING.md](RELEASING.md).
