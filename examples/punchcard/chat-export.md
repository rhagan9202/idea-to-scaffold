# Chat export: Punchcard

> A Node example: the planning chat for Punchcard, a zero-dependency Node 22 CLI, through stages 0–8 of the
> prompt pack. The user is Sam, a solo consultant. Everything outside the file markers is conversation.
> `its import examples/punchcard/chat-export.md --into punchcard-plan` turns it into a lite planning package.

---

**User:** *(pasted `00-primer.md`)*

**Assistant:** Ready for stage 1.

Before we start: is this a **lite** plan or a **full** plan? [lite]. I'd suggest full only if several people
or agents will build it at once, or the architecture needs agreeing before the build.

**User:** Lite. It's just me, with one or two Claude Code sessions and maybe a cloud agent for a couple of
well-defined pieces. But I do want a short architecture doc, because I want the modules split so two agents
can work at once without stepping on each other.

**Assistant:** Lite it is, with stage 4 (architecture) in and stage 5 (design) optional. I'll ask again at stage 5.

---

**User:** *(pasted `01-ideate.md`)*

> Here is my idea: I'm a part-time consultant. I log my hours in a plain text file in my notes repo, one line per
> block of work. At the end of every month I spend about an hour copying it into a spreadsheet, applying each
> client's rate and rounding rule, and building the invoice. I get the rounding wrong at least once a quarter.
> I want a small Node CLI that reads my log, checks it, totals it by client/project/week, applies rates and
> rounding, and prints a report or a Markdown invoice draft I can paste into my invoicing tool.

**Assistant:** Restated: *Punchcard turns a plain-text time log into checked, correctly rounded billable totals and
an invoice draft, so a solo consultant's month-end takes minutes instead of an hour. It's a local Node CLI with a
small library underneath, no service and no UI.*

Questions:
1. Who uses it: only you, or other consultants too (publish to npm)? [only you for now, but keep it publishable]
2. Do you already have a log format I should match, or can we define one? [define a simple one close to yours]
3. How are rates set: per client, per project, hourly only? [hourly per client, with per-project overrides]
4. What rounding rules do your contracts use? [round each entry up to 15 minutes]
5. Which outputs do you need: PDF invoices, CSV, JSON? [Markdown invoice draft, CSV for the accountant, JSON]
6. More than one currency? [one currency per client, never converted]
7. Integrations with Toggl, Harvest or an accounting tool? [none in v1]

**User:**
1. Only me. Zero runtime dependencies so I can drop it on any machine with Node 22.
2. My log looks like this; formalise it but keep it:
   ```text
   2026-11-03
     09:00-11:30 acme/checkout Refactor payment form #design
     1h30 globex/audit Review access logs
   ```
3. Hourly per client, with a per-project override (Acme's audit work is billed higher).
4. Two clients, two rules: Acme rounds **each entry up to 15 min**; Globex rounds **each day's total per project to
   the nearest 6 minutes** (0.1 h). So the rule has to be per client.
5. Markdown invoice draft, CSV for my accountant, JSON in case I script it. No PDF.
6. Acme pays EUR, Globex USD. Never convert; never add EUR to USD.
7. None.

**Assistant:** Three directions:
- **A. CLI + library over the text log** (recommended). Smallest thing that removes the month-end hour; the log
  stays yours and diffable.
- **B. Local web app with a timer.** Nicer capture, but it replaces a habit that already works and needs a UI.
- **C. Importer for Toggl/Harvest exports.** Useful only if you move off the text log; you aren't.

I recommend A. Agreed?

**User:** A.

<!-- file: planning/00-idea.md -->
```markdown
---
id: idea
title: Idea
status: approved
version: 0.1
updated: 2026-11-28
depends_on: []
---
# Idea

## The pitch
Punchcard reads a consultant's plain-text time log, checks it for mistakes, applies each client's rate and
rounding rule, and prints totals or a Markdown invoice draft. Month-end goes from an hour in a spreadsheet to
one command.

## Why now / why me
I bill two clients with different rounding rules and get one wrong every quarter. I already keep the log; the
arithmetic is the part that hurts.

## Rough shape
- A zero-dependency Node 22 library: parse the log, load a JSON config of clients and rates, check, round, bill,
  aggregate, format.
- A CLI on top: `punchcard check`, `punchcard report`, `punchcard invoice`.
- Money in integer cents; one currency per client; no conversion.

## Open questions
- Ranges that cross midnight (`23:00-01:00`): rare in my log. Parked as Could.
- A daily billing cap: not needed by either client today.

## Ideation notes
- Rejected **B (web app with timer)**: replaces a working habit and needs a UI.
- Rejected **C (Toggl/Harvest importer)**: I don't use them.
- Rejected PDF invoices: my invoicing tool makes the PDF; I only need the line items.
```
<!-- end file -->

---

**User:** *(pasted `02-vision-features.md`)*

**Assistant:** Lite plan, so I'll write `01-vision.md` only; features become headings in the requirements. Two
questions:
1. What does success look like in numbers? [month-end invoice prep under 5 minutes]
2. Anything you explicitly don't want? [timers, PDF, tax/VAT, multi-user, currency conversion]

**User:** 1. Yes, under 5 minutes, and zero rounding mistakes. 2. All of those. VAT is my invoicing tool's job.

<!-- file: planning/01-vision.md -->
```markdown
---
id: vision
title: Vision
status: approved
version: 0.1
updated: 2026-11-28
depends_on: [idea]
---
# Vision

## Problem
A solo consultant keeps a plain-text time log but turns it into invoices by hand each month: copying lines into a
spreadsheet, applying per-client rates and rounding rules, and totalling by project. It takes about an hour and
the rounding is wrong about once a quarter.

## Target users
| Persona | Context | Needs |
| ------- | ------- | ----- |
| Sam, solo consultant | Two or three clients, bills monthly, logs hours in a text file in a git repo | Correct totals and an invoice draft in minutes; catch log mistakes before they reach a client |

## Goals
- **G-1** — Month-end invoice preparation takes under 5 minutes from log to draft.
- **G-2** — Billing arithmetic is never wrong: amounts match hand-checked fixtures to the cent.
- **G-3** — Log mistakes (malformed lines, overlaps, unknown clients) are caught with file and line before billing.

## Non-goals
- Timers or any time-capture UI.
- PDF invoices, tax or VAT calculation, payment tracking.
- Currency conversion or totals across currencies.
- Multiple users or a server.

## Success metrics
| Metric | Target | Goal |
| ------ | ------ | ---- |
| Time from "month over" to invoice draft | < 5 min | G-1 |
| Amount differences against hand-checked fixtures | 0 cents | G-2 |
| Log mistakes found by `check` before invoicing, in the first three months | every one later found by hand | G-3 |

## Constraints & assumptions
- Node 22, ES modules, zero runtime dependencies.
- The log and config live in the user's own repo; Punchcard never writes to them.
- One currency per client.
```
<!-- end file -->

**User:** approve

---

**User:** *(pasted `03-requirements.md`)*

**Assistant:** Here are the requirements, grouped under feature headings (lite plan). Flags:
- **FR-007** (rounding) is the riskiest: "day" scope rounds each day's total *per project*, which is my reading
  of Globex's rule. Please confirm.
- **FR-014** (midnight) is Could; I've left it unscheduled.
- I made money integer cents everywhere (NFR-003) and listed rates in cents per hour in the config to avoid floats.

**User:** Confirmed on FR-007, per project per day. Fine on the rest. approve

<!-- file: planning/03-requirements.md -->
````markdown
---
id: requirements
title: Requirements
status: approved
version: 0.1
updated: 2026-11-28
depends_on: [vision]
---
# Requirements

The log format, by example:

```text
# November 2026
2026-11-03
  09:00-11:30 acme/checkout Refactor payment form #design
  13:00-13:45 acme Weekly sync
  1h30 globex/audit Review access logs #nb
```

A **day header** is an ISO date alone on a line. An **entry** is an indented line under it: a clock range
(`HH:MM-HH:MM`) or a duration (`2h`, `45m`, `1h30`, `1h30m`), then `client/project` (`client` alone means project
`general`), then a free-text note. `#word` tokens in the note are tags. Blank lines and lines starting with `#` are
ignored.

## Feature: Log parsing
Read the log into entries, and report every line that can't be read.

### FR-001 — Parse day headers and range entries
**Supports:** G-1 · **Priority:** Must

The system shall read day headers and clock-range entries into entries with date, start, minutes, client,
project, note and tags.

**Acceptance criteria**
- **Given** a day header `2026-11-03` and the entry `  09:00-11:30 acme/checkout Refactor form` **when** the log is parsed **then** there is one entry with date `2026-11-03`, start 540 (minutes after midnight), minutes 150, client `acme`, project `checkout` and note `Refactor form`.
- **Given** an entry whose second token is `acme` with no slash **when** parsed **then** its project is `general`.
- **Given** a note `Refactor form #design #nb` **when** parsed **then** the entry's tags are `["design", "nb"]` and the note is kept as written.
- **Given** blank lines and lines starting with `#` **when** parsed **then** they produce no entries and no errors.

### FR-002 — Parse duration entries
**Supports:** G-1 · **Priority:** Must

The system shall read duration entries, which have no start time.

**Acceptance criteria**
- **Given** entries `2h`, `45m`, `1h30` and `1h30m` **when** parsed **then** their minutes are 120, 45, 90 and 90 and their start is `null`.
- **Given** an entry `0m` or `90x` **when** parsed **then** it is a parse error (FR-003), not an entry.

### FR-003 — Report parse errors with line numbers
**Supports:** G-3 · **Priority:** Must

The system shall report every unreadable line with its file and line number, and keep parsing.

**Acceptance criteria**
- **Given** an entry line before any day header **when** parsed **then** there is an error `entry before any date` with that line number.
- **Given** a range `25:00-26:00` or `11:00-10:00` **when** parsed **then** there is an error naming the line, and no entry for it.
- **Given** three bad lines in one log **when** parsed **then** all three errors are reported, in line order, and the good lines still produce entries.

## Feature: Configuration
Clients, rates, currencies and rounding rules live in `punchcard.json`.

### FR-004 — Load and validate the config
**Supports:** G-2 · **Priority:** Must

The system shall load `punchcard.json`: `{ "clients": { "<id>": { "name", "currency", "rate", "rounding"?, "projects"?: { "<id>": { "rate" } } } } }`, where rates are integer cents per hour and `rounding` is `{ "unit": minutes, "mode": "up" | "nearest" | "down", "scope": "entry" | "day" }`.

**Acceptance criteria**
- **Given** a valid config **when** loaded **then** every client has its name, currency, rate, project overrides and a rounding rule (default `{unit: 1, mode: "nearest", scope: "entry"}`, which changes nothing).
- **Given** a client whose `rate` is missing, negative or not an integer **when** loaded **then** the error names the key path, such as `clients.acme.rate`.
- **Given** a rounding `mode` other than up, nearest or down, or a `scope` other than entry or day **when** loaded **then** the error names the key path.
- **Given** a config path that doesn't exist **when** loaded **then** the error is `config not found: <path>`.

## Feature: Checking
Catch log mistakes before they reach an invoice.

### FR-005 — Find overlapping entries
**Supports:** G-3 · **Priority:** Must

The system shall report range entries on the same day that overlap.

**Acceptance criteria**
- **Given** `09:00-10:00` and `09:30-11:00` on the same day **when** checked **then** there is an `overlap` finding naming both line numbers.
- **Given** `09:00-10:00` and `10:00-11:00` on the same day **when** checked **then** there is no finding.
- **Given** duration entries on a day with range entries **when** checked **then** durations are never reported as overlapping.

### FR-006 — Find unknown clients
**Supports:** G-3 · **Priority:** Must

The system shall report entries whose client isn't in the config.

**Acceptance criteria**
- **Given** an entry for client `initech` and a config without it **when** checked **then** there is an `unknown_client` finding with the entry's line number.
- **Given** a log whose clients are all in the config **when** checked **then** there are no findings.

## Feature: Billing
Turn minutes into money, per client rule.

### FR-007 — Round billable minutes per client rule
**Supports:** G-2 · **Priority:** Must

The system shall round minutes by the client's rule: per entry, or per day's total for each project.

**Acceptance criteria**
- **Given** the rule `{unit: 15, mode: "up", scope: "entry"}` **when** entries of 50, 45 and 1 minutes are rounded **then** they bill 60, 45 and 15 minutes.
- **Given** the rule `{unit: 6, mode: "nearest", scope: "day"}` **when** one project's entries on one day total 74 minutes **then** the day bills 72 minutes, and a total of 75 bills 78 (a half rounds up).
- **Given** no rounding rule **when** minutes are rounded **then** they are unchanged.
- **Given** an entry of 0 billable minutes and mode `up` **when** rounded **then** it bills 0.

### FR-008 — Compute amounts in integer cents
**Supports:** G-2 · **Priority:** Must

The system shall compute each billed line's amount as integer cents from its rounded minutes and rate.

**Acceptance criteria**
- **Given** 90 rounded minutes at 9500 cents per hour **when** billed **then** the amount is 14250 cents.
- **Given** a project with its own rate **when** billed **then** the project rate is used instead of the client's.
- **Given** 7 minutes at 10000 cents per hour (1166.67 cents) **when** billed **then** the amount is 1167 cents (half up).

### FR-013 — Non-billable entries
**Supports:** G-1 · **Priority:** Should

**Acceptance criteria**
- **Given** an entry tagged `#nb` **when** billed **then** its minutes are kept for reports and its amount is 0.
- **Given** a month with `#nb` entries **when** an invoice is drafted **then** they don't appear on it.

## Feature: Reports
Totals for a period, in a form for me, my accountant or a script.

### FR-009 — Aggregate billed lines
**Supports:** G-1 · **Priority:** Must

The system shall total billed lines by client, project, ISO week or day, over an inclusive date range.

**Acceptance criteria**
- **Given** billed lines for two clients **when** grouped by client **then** each row has the client's total minutes, amount and currency.
- **Given** grouping by project **when** aggregated **then** row keys are `client/project`.
- **Given** grouping by week **when** aggregated **then** keys are ISO weeks such as `2026-W45`; by day, keys are dates.
- **Given** `from` and `to` dates **when** aggregated **then** only lines dated in the inclusive range count.

### FR-010 — Format reports as table, CSV or JSON
**Supports:** G-1 · **Priority:** Must

**Acceptance criteria**
- **Given** aggregated rows **when** formatted as a table **then** columns are aligned, hours are `H:MM`, amounts have two decimals and the currency code, and there is a total row per currency.
- **Given** aggregated rows **when** formatted as CSV **then** the header is `group,minutes,hours,amount,currency` and a field with a comma or quote is quoted as RFC 4180 says.
- **Given** aggregated rows **when** formatted as JSON **then** it is `{from, to, by, rows: [{key, minutes, amountCents, currency}], totals: [{currency, minutes, amountCents}]}`.
- **Given** rows in EUR and USD **when** formatted in any format **then** totals are per currency, never summed across currencies.

## Feature: Invoices
A draft I paste into my invoicing tool.

### FR-011 — Draft a Markdown invoice
**Supports:** G-1 · **Priority:** Must

**Acceptance criteria**
- **Given** billed lines for `acme` in November 2026 **when** an invoice is drafted for `acme` and `2026-11` **then** it is Markdown with the client's name, the period, one line per project (hours, rate, amount) and a subtotal in the client's currency.
- **Given** no billable lines for the client in that month **when** drafted **then** the error is `no billable entries for acme in 2026-11`.

## Feature: Command line

### FR-012 — The punchcard command
**Supports:** G-1, G-3 · **Priority:** Must

`punchcard check [LOG] [--config FILE]`, `punchcard report [LOG] --by client|project|week|day [--from DATE] [--to DATE] [--format table|csv|json]`, `punchcard invoice CLIENT --month YYYY-MM [LOG]`. LOG defaults to `time.log` and the config to `punchcard.json`, both in the current folder.

**Acceptance criteria**
- **Given** a clean log **when** `punchcard check` runs **then** it prints `ok: N entries, H:MM` and exits 0; **given** findings or parse errors, it prints one `file:line: message` per problem and exits 1.
- **Given** an unknown command or flag **when** run **then** usage goes to stderr and the exit code is 2.
- **Given** `--version` or `--help` **when** run **then** it prints the version, or the commands, and exits 0.
- **Given** a log with parse errors or findings **when** `report` or `invoice` runs **then** it prints the problems and exits 1 without output, unless `--force`.

## Feature: Later

### FR-014 — Ranges that cross midnight
**Supports:** G-1 · **Priority:** Could

**Acceptance criteria**
- **Given** the entry `23:00-01:00` under `2026-11-03` **when** parsed **then** it is 120 minutes dated 2026-11-03.

---

## Non-functional requirements

| ID      | Category        | Requirement | Measure / target |
| ------- | --------------- | ----------- | ---------------- |
| NFR-001 | Maintainability | Tests and lint pass on a fresh clone; no runtime dependencies | `npm test` and `npm run lint` exit 0 on Node 22; `dependencies` in `package.json` is empty |
| NFR-002 | Performance     | Checking and reporting a year of log is instant | `check` plus `report` on a 5,000-entry log in under 1 s |
| NFR-003 | Correctness     | Money is never a float | Every amount is an integer number of cents; tests assert `Number.isInteger` |
| NFR-004 | Privacy         | Local only | No network access; reads only the log and config it is given |
| NFR-005 | Usability       | Errors are actionable | Every log error names file and line; exit 0 ok, 1 problems, 2 usage |

## Data & privacy
- Stored: nothing. Punchcard reads the log and config and writes to stdout.
- The log holds client names and work notes, which may be confidential: never sent anywhere, never logged.
- Retention: the user's own repo.
````
<!-- end file -->

---

**User:** *(pasted `04-architecture.md`)*

**Assistant:** Stack questions:
1. Node version? [22 LTS]
2. Test runner? [`node:test` with `node:assert/strict`, built in]
3. Lint? [Biome as the one dev dependency: one binary, no plugin tree]
4. CLI parsing? [`util.parseArgs`, built in]
5. Publish? [not yet; `private: true`]

**User:** All defaults. One thing: I want the CLI commands to be separate files so two agents can build `report`
and `invoice` at once.

**Assistant:** Then `src/cli.js` dispatches by name with a dynamic `import("./commands/<name>.js")`, so adding a
command never edits `cli.js`. Library modules are imported by path; `src/index.js` stays the version export until
we have a reason for a barrel file (a barrel would put every item in one file).

<!-- file: planning/04-architecture.md -->
````markdown
---
id: architecture
title: Architecture
status: approved
version: 0.1
updated: 2026-11-28
depends_on: [requirements]
---
# Architecture

## System context
```mermaid
flowchart LR
  user([Sam]) -->|punchcard check / report / invoice| cli[Punchcard CLI]
  cli -->|reads| log[(time.log)]
  cli -->|reads| cfg[(punchcard.json)]
  cli -->|stdout| out[report / CSV / JSON / invoice.md]
```

## Components
| ID | Responsibility | Tech | Serves |
| -- | -------------- | ---- | ------ |
| C-time | Clock times, ranges and durations to minutes; `H:MM` formatting | `src/time.js` | FR-001, FR-002 |
| C-parser | Log text to entries and line-numbered errors | `src/parse.js` | FR-001, FR-002, FR-003 |
| C-config | Load and validate `punchcard.json` | `src/config.js` | FR-004 |
| C-check | Overlap and unknown-client findings | `src/check.js` | FR-005, FR-006 |
| C-money | Rounding rules, cents arithmetic, money formatting | `src/money.js` | FR-007, FR-008, NFR-003 |
| C-bill | Entries plus config to billed lines | `src/bill.js` | FR-007, FR-008, FR-013 |
| C-aggregate | Group and total billed lines by key and date range | `src/aggregate.js` | FR-009 |
| C-format | Table, CSV and JSON renderers | `src/format/` | FR-010 |
| C-invoice | Markdown invoice draft | `src/invoice.js` | FR-011, FR-013 |
| C-cli | Argument parsing, dispatch, exit codes, one module per command | `bin/punchcard.js`, `src/cli.js`, `src/commands/` | FR-012, NFR-005 |

```mermaid
flowchart TD
  cli[C-cli] --> parser[C-parser] --> time[C-time]
  cli --> config[C-config]
  cli --> check[C-check]
  cli --> bill[C-bill] --> money[C-money]
  cli --> aggregate[C-aggregate]
  cli --> format[C-format]
  cli --> invoice[C-invoice]
```

## Data model
```mermaid
erDiagram
  ENTRY {
    string file
    int line
    string date
    int start "minutes after midnight, or null"
    int minutes
    string client
    string project
    string note
    string[] tags
  }
  BILLED_LINE {
    string date
    string client
    string project
    int minutes "rounded"
    int amountCents
    string currency
    bool billable
  }
  ENTRY ||--o{ BILLED_LINE : "rounded into"
```

A **billed line** is one rounded entry (scope `entry`) or one project's rounded total for a day (scope `day`).

## Key flows
```mermaid
sequenceDiagram
  participant U as Sam
  participant C as C-cli
  participant P as C-parser
  participant K as C-check
  participant B as C-bill
  participant A as C-aggregate
  participant F as C-format
  U->>C: punchcard report --by client
  C->>P: parseLog(text)
  P-->>C: entries, errors
  C->>K: checkLog(entries, config)
  K-->>C: findings (none)
  C->>B: bill(entries, config)
  B-->>C: billed lines
  C->>A: aggregate(lines, {by, from, to})
  A-->>C: rows, totals
  C->>F: format(rows, totals, "table")
  F-->>U: stdout
```

## Cross-cutting concerns
- **Errors:** library functions return `{ value, errors }` or throw `PunchcardError` with `file`, `line` and
  `code`; only `src/cli.js` prints and picks exit codes (NFR-005).
- **Config:** `punchcard.json` in the working folder, or `--config`.
- **Testing:** `node:test` and `node:assert/strict`; one test file per module under `tests/`; fixtures under
  `tests/fixtures/`; CLI tests spawn `bin/punchcard.js`. Test names start with the criterion they prove
  (`FR-007 AC2 ...`).
- **Deployment:** none; `npm link` for local use.

## Decisions
- ADR-0002 — Zero runtime dependencies on Node 22
- ADR-0003 — Money as integer cents, rounding minutes before money
````
<!-- end file -->

<!-- file: planning/adr/ADR-0002-zero-dependencies-node-22.md -->
```markdown
---
id: ADR-0002
title: Zero runtime dependencies on Node 22
status: approved
version: 0.1
updated: 2026-11-28
depends_on: [architecture]
---
# ADR-0002 — Zero runtime dependencies on Node 22

**Status:** Accepted

## Context
Punchcard should run on any machine with Node, and be easy to audit (it reads client data).

## Options considered
1. **Node 22 built-ins only** (`node:test`, `util.parseArgs`, `node:fs`), Biome as the one dev dependency.
2. Commander + Vitest + ESLint: familiar, but three dependency trees for a small tool.

## Decision
Option 1.

## Consequences
- No `dependencies` in `package.json`; adding one needs a person.
- Tests use `node --test`; arguments parse with `util.parseArgs`.
```
<!-- end file -->

<!-- file: planning/adr/ADR-0003-integer-cents.md -->
```markdown
---
id: ADR-0003
title: Money as integer cents, rounding minutes before money
status: approved
version: 0.1
updated: 2026-11-28
depends_on: [architecture]
---
# ADR-0003 — Money as integer cents, rounding minutes before money

**Status:** Accepted

## Context
Rounding mistakes are the reason this project exists. Floats make `0.1 + 0.2` problems likely.

## Options considered
1. **Integer cents everywhere**; round *minutes* by the client's rule first, then compute cents once per billed
   line with half-up rounding.
2. Decimal strings with a decimal library: exact, but a runtime dependency (ADR-0002).

## Decision
Option 1.

## Consequences
- Rates are configured as cents per hour.
- `amountCents(minutes, rateCents) = Math.floor((minutes * rateCents + 30) / 60)` for non-negative inputs.
```
<!-- end file -->

**User:** approve

---

**User:** *(pasted `05-design.md`)*

**Assistant:** This project has no screens. In a lite plan this stage is optional, and the CLI surface is already
pinned down in FR-012 and FR-010. Skip it?

**User:** Skip.

---

**User:** *(pasted `06-project-plan.md`)*

**Assistant:** In a lite plan the project plan is optional. Do you want milestones? [no: one backlog in priority
order]

**User:** No milestones. Just the backlog.

**Assistant:** Then every item has `Milestone: —`, and I'll number them `T-1.n` in priority order, as the lite
template does. The first item is the walking skeleton. I split the work so that after T-1.1, four library items
(time, config, money, aggregate) can run at once, and later `report` and `invoice` can run at once. Traceability:
every Must FR is covered; FR-014 (Could) is a proposed item. One flag: T-1.1 and T-1.10 list more than three
Touches; that is the setup and the CLI shell, which are hard to split.

**User:** Both `report` and `invoice` should add their usage to the README. approve

<!-- file: planning/07-backlog.md -->
```markdown
---
id: backlog
title: Backlog
status: approved
version: 0.1
updated: 2026-11-28
depends_on: [requirements, architecture]
---
# Backlog

The backlog is the **only** list of work items for this project. Items are in priority order: the first `todo`
item whose dependencies are `done` is next.

**Rules**
- One `### T-n.m — Title` heading per item. Permanent IDs are never reused or renumbered; only placeholder IDs (`T-new-...`) get renumbered, by `its renumber`.
- `Status` is one of: `proposed`, `todo`, `in-progress`, `blocked`, `done`, `dropped`.
- No milestones in this plan: every item has `Milestone: —`.
- Agents may add items with `Status: proposed` and change the `Status` of the item they are working on; anything else needs a human.

## Items

### T-1.1 — Project setup verified
- **Milestone:** —
- **Status:** todo
- **Satisfies:** NFR-001
- **Depends on:** —
- **Do:** Add Biome as the only dev dependency with a `lint` script (`biome lint .`) and a `biome.json`; add `bin/punchcard.js` that prints the version from `src/index.js` for `--version`; add `"bin"` to `package.json`; commit `package-lock.json`; make the smoke test run `bin/punchcard.js --version`.
- **Done when:** `npm test` and `npm run lint` pass on a fresh clone, the lockfile is committed, and `node bin/punchcard.js --version` prints `0.1.0`.
- **Verify:** `npm test`
- **Touches:** `package.json`, `package-lock.json`, `biome.json`, `bin/`, `src/index.js`, `tests/smoke.test.js`

### T-1.2 — Clock, range and duration helpers
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-002
- **Depends on:** T-1.1
- **Do:** `src/time.js`: `parseClock("09:00") → 540`, `parseRange("09:00-11:30") → {start, end, minutes}`, `parseDuration("1h30") → 90` (null for anything else), `formatHM(90) → "1:30"`. Ranges ending before they start are an error for now.
- **Done when:** FR-002's criteria and the range cases of FR-001 and FR-003 pass as unit tests.
- **Verify:** `node --test tests/time.test.js`
- **Touches:** `src/time.js`, `tests/time.test.js`

### T-1.3 — Config loader
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-004
- **Depends on:** T-1.1
- **Do:** `src/config.js`: `parseConfig(object)` and `loadConfig(path)`, validating as FR-004 says and filling defaults; errors are `PunchcardError` with the key path.
- **Done when:** Every FR-004 criterion has a test; fixtures under `tests/fixtures/config/`.
- **Verify:** `node --test tests/config.test.js`
- **Touches:** `src/config.js`, `src/errors.js`, `tests/config.test.js`, `tests/fixtures/config/`

### T-1.4 — Rounding and cents
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-007, NFR-003
- **Depends on:** T-1.1
- **Do:** `src/money.js`: `roundMinutes(minutes, rule)`, `amountCents(minutes, rateCents)` (ADR-0003), `formatMoney(cents, currency) → "142.50 EUR"`.
- **Done when:** FR-007's criteria and FR-008 AC1 and AC3 pass; every amount is asserted to be an integer.
- **Verify:** `node --test tests/money.test.js`
- **Touches:** `src/money.js`, `tests/money.test.js`

### T-1.5 — Log parser
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-001, FR-003
- **Depends on:** T-1.2
- **Do:** `src/parse.js`: `parseLog(text, {file}) → {entries, errors}` for the format in the requirements, using `src/time.js`.
- **Done when:** Every FR-001 and FR-003 criterion has a test, plus a realistic fixture log of two weeks.
- **Verify:** `node --test tests/parse.test.js`
- **Touches:** `src/parse.js`, `tests/parse.test.js`, `tests/fixtures/logs/`

### T-1.6 — Log checks
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-005, FR-006
- **Depends on:** T-1.3, T-1.5
- **Do:** `src/check.js`: `checkLog(entries, config) → findings` with `{code, file, line, message}`.
- **Done when:** Every FR-005 and FR-006 criterion has a test.
- **Verify:** `node --test tests/check.test.js`
- **Touches:** `src/check.js`, `tests/check.test.js`

### T-1.7 — Aggregation
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-009
- **Depends on:** T-1.1
- **Do:** `src/aggregate.js`: `aggregate(lines, {by, from, to}) → {rows, totals}` over billed lines (`{date, client, project, minutes, amountCents, currency}`), with ISO weeks computed without dependencies.
- **Done when:** Every FR-009 criterion has a test, including an ISO week that spans a year boundary.
- **Verify:** `node --test tests/aggregate.test.js`
- **Touches:** `src/aggregate.js`, `tests/aggregate.test.js`

### T-1.8 — Billing
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-008, FR-013
- **Depends on:** T-1.3, T-1.4, T-1.5
- **Do:** `src/bill.js`: `bill(entries, config) → lines`, applying each client's rounding rule (entry or day scope, per project), project rate overrides and `#nb`.
- **Done when:** FR-008 and FR-013 AC1 pass, including a mixed month for two clients with different rules.
- **Verify:** `node --test tests/bill.test.js`
- **Touches:** `src/bill.js`, `tests/bill.test.js`

### T-1.9 — Report formatters
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-010
- **Depends on:** T-1.7
- **Do:** `src/format/table.js`, `src/format/csv.js`, `src/format/json.js`, each `format(result) → string`, and `src/format/index.js` choosing by name.
- **Done when:** Every FR-010 criterion has a test.
- **Verify:** `node --test tests/format.test.js`
- **Touches:** `src/format/`, `tests/format.test.js`

### T-1.10 — CLI shell and check command
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-012, NFR-005
- **Depends on:** T-1.6
- **Do:** `src/cli.js` parses arguments with `util.parseArgs` and dispatches to `src/commands/<name>.js` by dynamic import; `bin/punchcard.js` calls it; `src/commands/check.js` implements `check`.
- **Done when:** FR-012 AC1–AC3 pass as tests that spawn `bin/punchcard.js`.
- **Verify:** `node --test tests/cli.test.js`
- **Touches:** `bin/punchcard.js`, `src/cli.js`, `src/commands/check.js`, `tests/cli.test.js`, `tests/fixtures/cli/`

### T-1.11 — report command
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-012, FR-010
- **Depends on:** T-1.7, T-1.8, T-1.9, T-1.10
- **Do:** `src/commands/report.js`: parse, check (refuse unless `--force`), bill, aggregate, format; document it in `README.md`.
- **Done when:** `punchcard report --by client` on the fixture log prints the expected table; FR-012 AC4 passes for `report`.
- **Verify:** `node --test tests/cli-report.test.js`
- **Touches:** `src/commands/report.js`, `tests/cli-report.test.js`, `README.md`

### T-1.12 — Invoice draft and command
- **Milestone:** —
- **Status:** todo
- **Satisfies:** FR-011, FR-013
- **Depends on:** T-1.8, T-1.10
- **Do:** `src/invoice.js`: `draftInvoice(lines, client, month) → markdown`; `src/commands/invoice.js`; document it in `README.md`.
- **Done when:** Every FR-011 criterion and FR-013 AC2 pass; the command prints the draft for the fixture month.
- **Verify:** `node --test tests/invoice.test.js`
- **Touches:** `src/invoice.js`, `src/commands/invoice.js`, `tests/invoice.test.js`, `README.md`

### T-1.13 — Ranges that cross midnight
- **Milestone:** —
- **Status:** proposed
- **Satisfies:** FR-014
- **Depends on:** T-1.5
- **Do:** Accept `23:00-01:00` as 120 minutes on the header's date.
- **Done when:** FR-014 passes.
- **Verify:** `node --test tests/time.test.js`
- **Touches:** `src/time.js`, `tests/time.test.js`
```
<!-- end file -->

---

**User:** *(pasted `07-agents.md`)*

**Assistant:** Here are `AGENTS.md` and `package.yaml`. No extra playbooks: the defaults cover this.

**User:** Add a held-out acceptance folder; I want to write a hand-checked November invoice myself and not show
it to the agents. approve

<!-- file: AGENTS.md -->
````markdown
# AGENTS.md — Punchcard

> Canonical instructions for every coding agent (Codex, Claude Code, Copilot, Cursor).
> Tool-specific files point here. Edit this file, not them.

## Project
Punchcard is a zero-dependency Node 22 CLI and library that turns a consultant's plain-text time log into checked,
correctly rounded billable totals, CSV/JSON reports and a Markdown invoice draft. It is for one person, runs
locally, and never touches the network.

## Source of truth
Planning docs live in `docs/planning/`. **Start at `docs/planning/README.md`**, the generated index. Every ID
reference is a link to its definition; follow links rather than searching.

1. `01-vision.md` — goals (G-n) and non-goals
2. `03-requirements.md` — features (as headings), requirements (FR-nnn, NFR-nnn) and acceptance criteria
3. `04-architecture.md` — components (C-name), data model, flows
4. `07-backlog.md` — **the only list of work items** (T-n.m), with status
5. `adr/` — decisions already made

Docs with `status: approved` are binding. If the code needs to diverge from an approved doc, stop and propose the
change (`docs/playbooks/update-plan.md`) instead of diverging silently.

## Stack & commands
- **Language / runtime:** JavaScript (ES modules), Node 22
- **Framework:** none (built-ins: `node:test`, `node:assert/strict`, `util.parseArgs`)
- **Setup:** `npm install`
- **Test:** `npm test`
- **Lint:** `npm run lint`
- **Run:** `node bin/punchcard.js --help`

Run test and lint before declaring any task done.

## Repository layout
```text
bin/punchcard.js   the command
src/               library modules (one per component) and src/commands/ (one per CLI command)
tests/             node:test tests, one file per module; fixtures in tests/fixtures/
docs/planning/     planning package (source of truth)
docs/playbooks/    repeatable procedures for agents
```

## How to work
1. `its next` prints the next ready item; `its start <ID>` (or `its start <ID> --worktree` in parallel) claims it.
2. Follow its links to the requirements and their acceptance criteria. `its show <ID>` prints any ID.
3. Write tests first. Name each test after the criterion it proves: `test("FR-007 AC2 day scope rounds to nearest 6", ...)`.
4. `its done <ID>` runs the item's Verify plus test and lint, and sets it `done` only if they pass. Commit with
   `<type>(<scope>): <summary> [T-n.m]` and `Refs: FR-xxx` in the body.
5. More work found? `its propose "Title" --satisfies FR-xxx`. Never keep TODO lists anywhere else.
6. Stuck? `its block <ID> --reason "..."` and stop. Never weaken, skip or delete a test to get past a check, and
   never touch `tests/acceptance/`.
7. After editing `docs/planning/`, run `its link .` and `its validate .`.

## Conventions
- ES modules, `"type": "module"`, named exports only, no default exports.
- Pure functions in the library; only `src/cli.js` reads files, prints and sets exit codes.
- Money is integer cents (ADR-0003); never store or return a float amount.
- Errors are `PunchcardError` (`src/errors.js`) with `code`, and `file`/`line` when they come from the log.
- Tests use `node:test` and `node:assert/strict`, one file per module.

## Boundaries
Ask a human before you:
- add any dependency (runtime or dev) or change `package.json` scripts
- change the log format, the config format, CLI commands or flags
- change an `approved` planning doc's IDs or scope
- touch CI, licensing or anything outside the item's Touches

## Playbooks
- `docs/playbooks/implement-task.md` — take one task from the plan to a reviewed commit
- `docs/playbooks/update-plan.md` — propose a change to the planning docs
- `docs/playbooks/write-adr.md` — record an architecture decision
````
<!-- end file -->

<!-- file: package.yaml -->
```yaml
spec_version: "0.1"
profile: lite

project:
  name: "Punchcard"
  slug: "punchcard"
  summary: "Turn a plain-text time log into checked billable totals and invoice drafts."
  license: "MIT"

stack:
  language: "javascript"
  runtime: "22"
  framework: "none"
  package_manager: "npm"
  test: "node:test"
  lint: "biome"

agents: [codex, claude, copilot, cursor]

commands:
  setup: "npm install"
  test: "npm test"
  lint: "npm run lint"
  run: "node bin/punchcard.js --help"
  acceptance: 'node --test "tests/acceptance/**/*.test.js"'

artifacts:
  planning/00-idea.md: approved
  planning/01-vision.md: approved
  planning/03-requirements.md: approved
  planning/04-architecture.md: approved
  planning/07-backlog.md: approved

first_task: ""
```
<!-- end file -->

---

**User:** *(pasted `08-export.md`)*

**Assistant:** Consistency check:
- IDs: every referenced ID is defined once. `C-*` components are defined in the architecture table.
- Traceability: every FR names a goal; every todo item satisfies at least one requirement.
- Must FRs not covered: none. FR-001 (T-1.5), FR-002 (T-1.2), FR-003 (T-1.5), FR-004 (T-1.3), FR-005 and FR-006
  (T-1.6), FR-007 (T-1.4), FR-008 (T-1.8), FR-009 (T-1.7), FR-010 (T-1.9, T-1.11), FR-011 (T-1.12), FR-012 (T-1.10,
  T-1.11).
- Task lists outside the backlog: none.
- Drafts: none; everything is approved. No glossary (lite plan, terms are defined in the requirements).

Exporting.

*(The export above is the latest version of each file; the importer takes the last copy of each path.)*
