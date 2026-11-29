---
id: update-plan
title: Update the plan
description: Ask for a change to the planning docs when implementation reveals a gap, conflict or better approach; the lead makes it on the integration branch.
status: approved
version: 0.2
updated: YYYY-MM-DD
depends_on: []
---

# Playbook: update the plan

The planning docs change on the integration branch, through the lead: a person, or the lead agent working there.
An agent working an item doesn't edit `docs/planning/`. The gate refuses an item's branch that does, as a change
outside the item's scope, and that includes clarifications. The exceptions are the changes `its` makes for you: the
item's status (`its start`, `its done`, `its block`) and new proposals (`its propose`).

## Working an item: ask

1. Stop at the gap. State it in one or two sentences, citing the IDs involved (`FR-012 AC3 doesn't say what an
   empty log reports`), and say what you think the doc should say.
2. Run `its block <ID> --reason "..."` with that text, or put it in your result in an unattended run. Work the plan
   doesn't have yet is a proposal instead: `its propose "Title" --satisfies FR-xxx`.
3. Leave the docs as they are. The lead changes them and unblocks the item.

## As the lead: a clarification

A clarification makes an approved doc say more precisely what it already meant: a typo, a missing detail, an
acceptance criterion worded more exactly. It adds, removes and renames no ID, and changes no scope, priority or
architecture. If you are not sure it is only a clarification, treat it as a plan change.

1. Edit the doc on the integration branch. Keep its `status`; bump `version`.
2. Commit it on its own, with `Plan: <doc> — <what changed>` in the body.
3. Run `its link .` and `its validate .`, then `its unblock <ID>` for the item that asked.

## As the lead: a plan change

Anything that adds, removes or changes the meaning of an ID, or changes scope, priority or architecture.

1. State the problem in one or two sentences, citing the IDs involved (`FR-012 conflicts with ADR-0002`).
2. Edit the affected planning docs on a branch. Never renumber permanent IDs (`its renumber` only gives placeholder `T-new-...` items their permanent ID). Mark removed items with strikethrough and a reason.
3. Set the edited docs' `status` to `review` and bump `version`. Update the docs that mention each changed ID:
   `its show <ID>` lists them (without `its`, the nav block's **Referenced by** line lists every doc that refers to this one).
4. Run `its link .` and `its validate .` if available, so links, backlinks and the planning index match.
5. If the change is structural, add an ADR with `write-adr`.
6. Open a PR (or present the diff) titled `plan: <summary>` and wait for a human to approve before building on it.

**Done check:** a clarification keeps the doc's status with a bumped version; a plan change leaves every changed doc
in `review`. Either way IDs are intact and the reason is written down.
