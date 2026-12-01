---
title: "A failed e2e case is dismissed by an id from its name, driver, assert, goal and url"
author: Reggie
date: 2026-12-01
branch: fix-520-dismiss-e2e
cost: { minutes: 26, tokens: 393792 }
id: l-a7c5f547
scope: repo
status: active
src: agent
touches:
  - bin/fc_e2e.py
  - bin/fc_review.py
  - bin/fc_taskreview.py
  - bin/fc_ledger.py
  - bin/fc_verify.py
  - bin/fc_status.py
  - docs/verify.md
---

## Decided
- A failed e2e case prints an id (fc_review.e2e_id: finding_id of the file "e2e case <name>" and a note of its driver, assert, goal and url, whitespace aside), so `review --dismiss` takes it like a review finding, a design mismatch or an acceptance row (#520). The id is computed from the case as verify.json holds it, in e2e_stage before any shard moves its paths or expands its ports, so every shard and every round gives the same id.
- A dismissed case still runs. Its record keeps exit 1 and gets `dismissed` (the reason) in place of a finding, so the stage passes, no fixer is sent to it, fix_answers does not count it as a reproduced failure, the ledger row says `dismissed` and fc_status does not count it. A tool error is never dismissable: it has no finding and still fails.
- last_confirmed reads the last round's `e2e` records, which carry `id` and `case` (the note), so a dismissal needs no case config at hand.

## Tried and ruled out
- Skipping a dismissed case to save its time: the issue asks that it still runs, so a case that starts passing shows.
- Putting the id in the case dict (verify.json): extra keys reach jev_e2e and the driver, and it would change the case.

## Watch out
- The id holds the case text after at_root has moved a path (a verify at the stack top in a slot): an assert that names the main checkout by absolute path gets another id when the verify stops standing in the slot. Relative `.compose/<project>/e2e/...` paths do not move and keep it.
- Scratch repro without model keys: a hand-made .compose/<p>/verify.json with `review` and `jev_acceptance` false and `driver` cases, then `compose verify --project <p> --skip-review --fix 0` (a smoke run, results/smoke.json).
