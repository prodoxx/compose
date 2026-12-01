---
title: "A team lead idle on a working report wakes the manager once, as the idle stall (#505)"
author: Reggie
date: 2026-12-01
branch: fix-505-507-watch
cost: { minutes: 9, tokens: 143777 }
id: l-99972421
scope: repo
status: active
src: agent
touches:
  - bin/fc_watch.py
  - tests/test_supervision.py
---

## Decided
- No new stall kind: the line is `stall=idle agent=<lead>` (fc_watch.watch_stalls) with a different text, so the team lead's own watch already drops it (watch_filter drops `stall=idle agent=<me>`: the lead must not wake itself) and the manager's quiet watch wakes on it (URGENT matches `stall=`).
- The turn has ended when herdr's agent status for the lead is `idle` or `done`. herdr's `done` means "turn ended, unseen", not a compose `done` report; the manager once read it as a lost done. The existing `idle` stall treats both alike.
- Work in flight is a rule, not a snapshot: a task pending or on hold, a live run, a teammate herdr shows working (at_work), or a live run, resume or verify of this project in ~/.compose/live (fc_update.live_work). The last one matters because a lead waiting on a background verify looks idle in herdr with its last report `working`, and must not wake the manager.
- Once per report: the fired key is the report's own time (`idle-working:<at>`), not the idle spell, so a lead that flaps idle, working, idle on one report wakes nobody twice, and a newer working report is watched again.

## Tried and ruled out
- Letting `closable` cover the lead (drop `n != orch`): its nudge says "report done", wrong for a lead, and it is skipped on purpose.

## Watch out
- The stall waits `limit` (stall_seconds, 240 by default) from when the watch first saw the lead idle (seen[orch]), so a watch started long after the lead stopped fires one window after it starts.
- Left as is: `closable` only looks at herdr `idle`, not `done`, for other teammates.
