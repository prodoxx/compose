---
title: "e2e driver's browser killed before the assert when bp launch is slow (#515)"
author: Reggie
date: 2026-12-01
branch: fix-515-e2e-browser-settle
cost: { minutes: 9, tokens: 143777 }
id: l-916a7407
scope: repo
status: active
src: agent
touches:
  - bin/fc_proc.py
  - bin/fc_jev.py
---

## Decided
- Root cause confirmed: fc_proc.run watches descendants every 1 s and settle() ends every one seen in another group when the command exits. `bp launch` spawns the browser detached but stays its parent until the first screenshot, so a launch longer than one look gets the browser recorded and killed at the driver's exit, before the assert. A quick launch is never sampled as a child and survives, so the outcome depended on timing.
- Fix: `fc_proc.keep()` / `run(..., keep=)`. A command run with a Keep hands what it left behind to the Keep (its watch stops, the rest of its group and what it started outside it are snapshotted by pid and start time) instead of settling; the Keep ends it all once, when its context ends. driver_e2e puts the driver and the assert under one keep, so one settle after the assert. Every other caller of run, timed and settle is unchanged (keep defaults to None).
- The Keep never signals a group by its leader's pid: that group may be gone and the pid reused during a 10 minute assert. It signals each held process, verified by start time. It registers in fc_proc.HOOKS, because a SIGTERM skips the context manager's finally.
- A real visible `bp launch` through driver_e2e with a BP_CHROME wrapper sleeping 3 s: before the assert `bp list` saw the browser, afterwards the port was closed.

## Tried and ruled out
- Ignoring a descendant until its parent exited (issue question 3): it would miss the runner-server case, whose parent dies early and leaves it under pid 1.
- Settling only what is left after the leader's own children are gone (question 2): a browser still being launched is exactly a child at that moment.
- Keeping WATCHED[pid] alive and calling settle(pid) after the assert: pid reuse over a long assert, and the group check would signal an unrelated group.

## Watch out
- A launch quicker than one watch look is never recorded, so nothing leads to its browser later and it is NOT ended after the case (it survives, as before). Closing that needs a different way to find the browser (an env marker or bp's own pid report), not a sampling interval.
- jev_e2e (the non-driver case) still runs its assert through run_limited with a settle; no browser there is the assert's.
