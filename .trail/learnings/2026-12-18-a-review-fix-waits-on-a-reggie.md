---
title: "A review fix waits on a side ref until its regression test is proven"
author: Reggie
date: 2026-12-18
branch: main
cost: { minutes: 60, tokens: 200000 }
id: l-7c3f0a18
scope: repo
status: active
src: agent
touches:
  - bin/fc_implement.py
  - bin/fc_regproof.py
  - bin/fc_reviewfix.py
  - bin/fc_reviews.py
---

## Decided

- A review fix's commits go to `refs/compose/<project>/review/<task>` (result key `land`), not to the task branch. `fc_regproof.prove` moves them onto the task branch only when the regression test is proven. Before, the branch held the unproven or failed fix and the next early push published it.
- The saved `<task>.passed.json` restore stays: a failed fix still overwrites `<task>.json`, and without it the task would drop out of the stack.

## Watch out

- The restored result's mtime is newer than every sibling record's `since`, so `fc_reviews.result()` reads it as the sibling's passed fix. That is why a failed fix escalates every thread handed with it in one step (#607).
- Order matters for a kill between steps: `abandon` restores the result first and archives the comments last, and `regress` writes the passed result before it archives the comments.

In the code: `fc_reviews.poll` (`escalate`), `fc_reviewfix.abandon`, `fc_regress.regress`.
