---
title: "A load hold ends below the low of the process that began it (#503)"
author: Reggie
date: 2026-11-28
branch: worktree-agent-a16d4aace45152a93
cost: { minutes: 28, tokens: 159619 }
id: l-8b6b6103
scope: repo
status: active
src: agent
touches:
  - bin/fc_load.py
  - bin/fc_watch.py
  - bin/fc_status.py
  - bin/fc_run.py
  - tests/test_load.py
  - tests/test_supervision.py
  - tests/hermetic.py
---

## Decided
- Cause of the load hold flipping every few seconds: every compose process on the machine writes one `~/.compose/load.json`, but each decided with its own limits. A process with no `load` block (project code and model tools get an empty scratch COMPOSE_CONFIG with the same HOME, see fc_core.clean_env) held at 1.5 x cores, a process on the user's config released the hold at once, and each flip was a log entry and a wake of the watch.
- A hold (`held_lim`) and a warning (`warn_lim`) now keep the limits of the process that began them in the state, and end only below that `low`. Each log entry carries `limits`, the marks that decided it, and a memory hold carries `level`. The watch lines, `compose status`, `run` and `fc_load.wait` print those marks, never the printing process's own.
- The watch prints no load lines when `COMPOSE_NO_LOAD=1`.

## Tried and ruled out
- Making every process read the same limits: the scratch config is deliberate (it keeps project code from reading the user's keys and models), so a process cannot find the user's config, and a hold would still need the limits of whoever began it to be stable.

## Watch out
- Not changed: memory pressure has no hysteresis (a level moving between 1 and 2 still holds and releases), and the watch does not hold back a hold that ends within seconds. If those flap in practice, that is a separate fix.
- tests/hermetic.py sets COMPOSE_NO_LOAD=1, so a watch test of load lines must set it to "0" now that load_lines honours it.
- A load.json written before this change has no `held_lim` or `limits`: the first process to see it falls back to its own marks.
