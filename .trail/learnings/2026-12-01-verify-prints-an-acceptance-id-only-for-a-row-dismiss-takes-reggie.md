---
title: "Verify prints an acceptance id only for a row review --dismiss takes"
author: Reggie
date: 2026-12-01
branch: fix-528-dismiss-proven-row
id: l-528d15m1
scope: repo
status: active
src: agent
touches:
  - bin/fc_accept.py
  - bin/fc_review.py
  - docs/verify.md
---

## Decided
- fc_review.dismissable(row) is the one rule for an acceptance row: not MET, no proven_by, not dismissed. fc_accept prints an id only when it holds, and last_confirmed (what `review --dismiss` validates against) uses it too, so the two cannot disagree (#528).
- A row a passing test proves prints as `proven` with its ledger event and no id: it already passes (fc_accept pass rule), so a dismissal would change nothing. A row already dismissed prints no id either.

## Tried and ruled out
- Letting dismiss accept a proven row's id: it would write a dismissal and a ledger event that change no pass decision, and keep offering a command that has no effect.

## Watch out
- A failed e2e case that is dismissed still prints its id in its `dismissed by the team lead` line (undo hint), and dismiss refuses that id like any dismissed id.
