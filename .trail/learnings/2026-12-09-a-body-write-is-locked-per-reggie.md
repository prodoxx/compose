---
title: "A body write is locked per issue and read back: decide and update --section never lose a change silently (#550)"
author: Reggie
date: 2026-12-09
branch: fix-550-551-decide
cost: { minutes: 9, tokens: 217091 }
id: l-923da5d3
scope: repo
status: active
src: agent
touches:
  - "bin/fc_linear_cmd.py#await_write"
  - "bin/fc_decide.py#write_map"
  - "bin/fc_decide.py#clear_elsewhere"
  - "bin/fc_decide.py#cmd_decide"
  - "bin/fc_decide.py#cmd_retract"
  - "bin/fc_decide.py#not_theirs"
  - "bin/fc_waiting.py#open_item"
  - "bin/fc_buildgos.py#retract"
---

## Decided
- Linear takes the whole description, so decide and linear update read, change and write it whole. Two guards, both in shared code: fc_linearlock.issue_lock (flock under ~/.compose/locks, one file per issue id) around read to served-write in cmd_decide, verb_update and clear_elsewhere; and await_write now reads the body back and raises LostWrite (a RuntimeError, so cmd_linear exits 1 and decide says 'not recorded') when a line the write added is missing or a line it removed is back.
- The read-back compares lines as word tuples after linear_markdown, so Linear punctuating a line its own way never reads as a loss.
- It is no retry: a lost change is reported and the caller repeats it. A retry needs the whole decide build to run again on the fresh body.
- clear_elsewhere reads each other map again under that map's lock, and takes its lock only after the decide's own lock is released, so two decides on a feature and its story cannot wait on each other.
- --quote repeats and pairs with the decisions in order: --new, --drop, then the old Q1: A answers. A call that records n decisions takes n quotes; one message that answered two is passed twice (the approval plus build go case). --accept-all lines share the last quote ('the rest as you say'), and alone take one.
- not_theirs refuses a quote that opens with a bracket header, says 'crew prompt', or names <project>-<role>. It is a guard against the relayed-prompt mistake, not a proof of who spoke.
- --retract D<n> --reason strikes the live line with its tag cut (STRUCK_TAG), keeps the text, the closes note and the reason on it, and takes back a build go recorded from that line (fc_buildgos.retract). It goes through check_replaces, so once stories exist it needs a change of course. It does not reopen the question the line closed: the question text is gone from the map, so the team lead asks it again.
- A waiting item shows the text it is given now: open_item and reconcile_decisions refresh line and recommendation of an open item with the same key.

## Tried and ruled out
- Checking only the writer's own change cannot see the order where another writer's later write replaces ours after ours was served; only the lock closes that, and a person editing in Linear is not covered.
- Locking on the uuid and the identifier both (nested): two processes using different forms would take them in different orders and wait on each other forever.
- Refusing several --new with one quote only when none carries --closes: the issue's case was exactly the ones without --closes.
- Checking that a quote relates to the decision: no text test tells that apart from the product owner saying yes to a recommendation.

## Watch out
- The lock key is the id as given, so ENG-7 and its uuid are two locks; callers pass the identifier. The other whole-body writers (fc_quick, fc_readiness, fc_repolist, fc_route, fc_regress) get the read-back through await_write but take no lock yet.
- fc_linear_cmd.py is at the 600-line limit: the update verb is a thin lock wrapper around update().
- Tests and callers that pass quote as a string still work (cmd_decide accepts a string or a list), but a call with two decisions and one string is now refused.
