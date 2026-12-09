---
title: "A task can start ahead of an outside blocker on the team lead's recorded say; a go on an epic reaches its features through the feature's stored parent"
author: Reggie
date: 2026-12-09
branch: fix-535-529-gates
cost: { minutes: 6, tokens: 117891 }
id: l-7dceaa01
scope: repo
status: active
src: agent
touches:
  - bin/fc_buildgos.py
  - bin/fc_linear.py
  - bin/fc_tasks.py
  - tests/test_build_go.py
  - tests/test_linear_cli.py
---

## Decided
- #529: `compose hold --release <task> --reason "..."` on a task that waits on an outside Linear blocker (waits_on, not hold.json) writes results/wait-releases.json {task: {blockers, reason, at}} and comments the reason on the task's issue.
  fc_tasks.waiting takes the releases and drops those blocker ids for that task only; fc_run recomputes the waits every pass, so a live run starts the task, and fc_status shows it pending.
  The blocked-by link stays in Linear. Without --reason the command prints itself and changes nothing. A route or repo hold is no blocker and is never released this way.
- #535: the sync stores the feature's parentId (fc_linear payload, fc_tasks.sync_tasks), fc_buildgos.issues_of carries it, and chain climbs on from the feature to the epic.

## Tried and ruled out
- Writing the release into hold.json: a hold is a pause the run adds on top of waits, and waits are recomputed from the sync, so the release would be re-held at once.
- Letting a project setting free the blocker for the whole project: the release is the team lead's call per task, with a reason on record.

## Watch out
- A project synced before the #535 fix has no feature parentId until it syncs again; the go gate re-reads Linear first when a key is set, so it heals itself, but a stdin sync must carry feature.parentId.
- A release is keyed by blocker ids: a blocker a later sync adds holds the task again.
