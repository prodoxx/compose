---
title: "A body write is locked per issue and read back: decide and update --section never lose a change silently (#550)"
author: Reggie
date: 2026-12-09
branch: fix-550-551-decide
cost: { minutes: 5, tokens: 135520 }
id: l-923da5d3
scope: repo
status: active
src: agent
touches:
  - "bin/fc_linear_cmd.py#await_write"
  - "bin/fc_decide.py#write_map"
  - "bin/fc_decide.py#clear_elsewhere"
---

## Decided
- Linear takes the whole description, so decide and linear update read, change and write it whole. Two guards, both in shared code: fc_linearlock.issue_lock (flock under ~/.compose/locks, one file per issue id) around read to served-write in cmd_decide, verb_update and clear_elsewhere; and await_write now reads the body back and raises LostWrite (a RuntimeError, so cmd_linear exits 1 and decide says 'not recorded') when a line the write added is missing or a line it removed is back.
- The read-back compares lines as word tuples after linear_markdown, so Linear punctuating a line its own way never reads as a loss.
- It is no retry: a lost change is reported and the caller repeats it. A retry needs the whole decide build to run again on the fresh body.
- clear_elsewhere reads each other map again under that map's lock, and takes its lock only after the decide's own lock is released, so two decides on a feature and its story cannot wait on each other.

## Tried and ruled out
- Checking only the writer's own change cannot see the order where another writer's later write replaces ours after ours was served; only the lock closes that, and a person editing in Linear is not covered.
- Locking on the uuid and the identifier both (nested): two processes using different forms would take them in different orders and wait on each other forever.

## Watch out
- The lock key is the id as given, so ENG-7 and its uuid are two locks; callers pass the identifier. The other whole-body writers (fc_quick, fc_readiness, fc_repolist, fc_route, fc_regress) get the read-back through await_write but take no lock yet.
- fc_linear_cmd.py is at the 600-line limit: the update verb is a thin lock wrapper around update().
