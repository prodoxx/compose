---
title: "A story's own criteria are judged at verify and hold the roll-up (#558)"
author: Reggie
date: 2026-12-10
branch: worktree-agent-a7ff0dfe181192c4e
cost: { minutes: 20, tokens: 106028 }
id: l-ae9214e1
scope: repo
status: active
replaces: l-9f2fc531
src: agent
touches:
  - bin/fc_ac.py
  - bin/fc_accept.py
  - bin/fc_verify.py
  - bin/fc_review.py
---

## Decided
- Verify asks Jev one request per story (fc_accept.story_acceptance) as a pseudo task story-<issue id> run through jev_acceptance itself, so the confirm call, re-ask, kept verdicts and dismissal ids are the task judge's. Its criteria are those a built code task names in covers:, its code the own changes of those tasks (fc_accept.own_changes).
- The rows go to results/story_acceptance.json with the commit and the gate, replaced whole by every verify and removed when verify judges no story or the story judge fails. fc_ac.hold(issue, target, proj) reads it at every roll-up (linear_roll_up, linear_reconcile, linear_merged now takes proj=).
- Holds: a NOT_MET the confirm call confirmed, a row with no answer, a criterion some task names but the file has no row for; UNCLEAR only when acceptance_gate was on. A story with no entry is never held (no stranding). A dismissal is read live from dismissed.json, so no new verify is needed.
- It never fails verify and has no fix round: a story criterion has no single task a fixer could edit, so the hold is on the story, and the way out is a fix, a test or review --dismiss.

## Ruled out
- Putting story rows into the task acceptance rows: they would change acceptance_gate's pass and feed the fix round with a task id that is no task.

## Watch out
- fc_ac ranks below fc_review (tests/modules/rank.txt), so hold reads dismissed.json itself and the row ids stored by verify; fc_review reads fc_ac.STORE.
- The verdict is the last verify's, not compared to the tip at roll-up time: a roll-up between verifies reads the older verdict.
