---
title: "A review fix moves its task branch only once it passed, and a failed fix escalates its siblings"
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
  - bin/fc_reviewfix.py
  - bin/fc_reviews.py
---

## Decided

- A review fix is a plain fix since 2026-12-25: the task's own check proves it, and `run_task` moves the task branch only when it passed, so no failed fix is pushed. Before, it waited on a side ref for a regression test's proof, which could take up to an hour per comment round, as the product owner reported.
- The saved `<task>.passed.json` restore stays: a failed fix still overwrites `<task>.json`, and without it the task would drop out of the stack.

## Watch out

- The restored result's mtime is newer than every sibling record's `since`, so `fc_reviews.result()` reads it as the sibling's passed fix. That is why a failed fix escalates every thread handed with it in one step (#607).
- Order matters for a kill between steps: `abandon` restores the result first and archives the comments last, and `run_task` writes the passed result before it archives the comments.

In the code: `fc_reviews.poll` (`escalate`), `fc_reviewfix.abandon`, `fc_implement.run_task`.
