---
title: "A stack already pushed keeps the base its layers stand on, and a forced stop of the team lead ends its verify"
author: Reggie
date: 2026-12-18
branch: worktree-agent-a424bad3fad30b477
cost: { minutes: 60, tokens: 300000 }
id: l-3c9a51e7
scope: repo
status: active
src: agent
touches:
  - bin/fc_stack.py
  - bin/fc_drift.py
  - bin/fc_layers.py
  - bin/fc_lead.py
  - bin/fc_update.py
  - bin/fc_ship.py
  - tests/test_layers.py
  - tests/test_stack_drift.py
---

## Decided
- #602: a base behind its upstream built the layers on the upstream, so a verify gate and the submit after it silently rebuilt a pushed stack on newer commits and force-pushed what verify never tested. `register_stack` now keeps the base the lowest pushed layer forks from (`fc_drift.pushed_base`) while the local base is behind and no layer has landed. The way onto the newer base is to move the local base forward (`git pull --ff-only`): no new option.
- #623: a verify is detached on purpose (a closed tab must not end it), so `crew stop --force` on the team lead left it running and a pass then submitted. `fc_lead.cmd_crew` sends the project's live verify a SIGINT after a forced stop of the orchestrator; SIGINT is Ctrl-C in the work, so its submit never starts. A plain stop does not: a lead that reported done may have a submit in flight.
- #624: two new layers above a recorded one were both named `layer-03` (the name taken by the first was not added to `recorded`), so the second was cut over the first. A cherry-pick that fails with no file in conflict now says what git said instead of `no file git names`.

## Tried and ruled out
- #584 (what is left): a synthetic 80-branch chain with a fix at branch 5 relinearizes in about 16 s, 0.2 s a branch, spread over many small git calls (merge-base, for-each-ref, rev-parse, rebase, cherry); no hot spot. A cost that follows only the changed layers needs the layers cached by their commits instead of cut again with cherry-picks, which is a design change.

## Watch out
- `pushed_base` reads layer-heads.json `pushed`, written only by a submit. A stack that was pushed by hand has none, so it still builds on the upstream until `compose stack --adopt origin` or a submit records it.
