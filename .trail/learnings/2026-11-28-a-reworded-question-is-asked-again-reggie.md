---
title: "A reworded question is asked again: the ask is keyed by its text on the map, not only its id"
author: Reggie
date: 2026-11-28
branch: worktree-agent-af2ce1c03139a0840
cost: { minutes: 29, tokens: 217168 }
id: l-4791fb1a
scope: repo
status: active
src: agent
touches:
  - bin/fc_planner_brief.py
  - docs/cli.md
  - tests/test_linear_cmd.py
---

## Decided
- `results/asked.json` records, next to the time, a `sig` of what the map says of each asked question (question, recommendation, why; `fc_ask.question_sig`). `ask_gate` counts an id as already asked only when its recorded sig equals the map's now, so a question rewritten on the map goes out as a new ask with its own time and its own one reminder (#499).
- The waiting list followed: `fc_waiting._open_wanted` used to treat any ask whose ids an open ask already held as a reminder, so the rewritten ask went out but the list kept the old line and recommendation. A covered ask that is not a `reminder:` line now closes the old item as `replaced` and opens its own.
- The sig comes from the map, not from the one-line message: the message is what an agent can reword at will to get past the gate, the map is what the product owner reads with `compose decisions`.

## Watch out
- With no map read (no Linear key, or Linear down) the sig is empty and the ask is keyed by id alone, as before.
- An asked.json record written before this change has no sig, so with a map readable it counts as changed: one repeat of an old ask gets through after an update.
