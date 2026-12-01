---
title: "A piped payload reads Duplicate and Won't Do as canceled"
author: Reggie
date: 2026-12-01
branch: fix-518-513-linear-states
cost: { minutes: 7, tokens: 142162 }
id: l-34b951eb
scope: repo
status: active
src: agent
touches:
  - "bin/fc_tasks.py#piped_status"
  - "bin/fc_linear.py#linear_cancel"
---

## Decided
- `sync --stdin` and `spec-check --stdin` both read their payload through fc_tasks.piped, which runs each issue's and each blocker's status through fc_tasks.piped_status: the team's name becomes compose's (fc_states.canonical), then Canceled for an optional `statusType: canceled` or for the names Duplicate and Won't Do (PIPED_CANCELED).
- PIPED_CANCELED is its own list and not part of CANCELED, which keeps the 2026-11-22 ruling: linear_cancel picks its target as type canceled and name in CANCELED, and a cancel never lands in Duplicate.
- A team's own canceled-type name (not Duplicate or Won't Do) is only readable from a piped payload through `statusType`; the name alone says nothing.
- `cancel --into` reads the issue again after its move (a second apart, up to three times) and moves it back when the state is not Canceled, because Linear may file an issue under Duplicate once the duplicate relation exists.
  The relation was already created before the move, so reordering would not have helped if Linear does it late.

## Tried and ruled out
- Adding "duplicate" to fc_tasks.CANCELED: see the 2026-11-22 learning.
- Reordering the cancel so the relation comes first: it already did.

## Watch out
- Not verified against real Linear: whether Linear moves an issue to Duplicate after issueRelationCreate at all, and how late.
  The re-read is the guard if it does; it costs one second per `--into` cancel.
- This replaces the 2026-11-22 note that a `sync --stdin` JSON must say Canceled.
- fc_linear.py sits at 600 of 600 lines.
