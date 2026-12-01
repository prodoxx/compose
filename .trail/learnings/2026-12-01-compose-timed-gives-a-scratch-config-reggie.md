---
title: "compose timed gives a scratch config, so workspace-dependent commands refuse there"
author: Reggie
date: 2026-12-01
branch: fix-517-timed-scratch-config
cost: { minutes: 6, tokens: 131902 }
id: l-86281bbc
scope: repo
status: active
src: agent
touches:
  - bin/compose.py
---

## Decided
The refusal sits in one place: fc_config.refuse_scratch, called from main() right after argument parsing, before run, verify and resume detach and write their log.
The table fc_config.NEEDS_WORKSPACE lists what refuses: commands that spend the workspace's keys, start implementers or teammates, or write its Linear and PRs (run, resume, verify, review, bench, triage, stack, land, clean, testcrews, designcrews, crew start and restart).
Commands that only read local files (workspace, status, projects, cost, show, tasks) keep working under timed, since tests of compose itself use them.
sync, linear, delivery, prd and factory were left alone: they already stop on a missing Linear key with needs_linear_key, which names the scratch config.
compose timed prints no extra stderr line when its command is compose: spotting that from a shell line is a guess (sh -c, wrappers, python3 bin/compose.py), it would add noise to every harmless call, and the refusal now names timed where it matters.

## Tried and ruled out
Calling the helper from each cmd_* (as the issue suggested) was dropped: one dispatch check cannot be forgotten by a new command and runs before the detach that opens a log in the project.

## Watch out
A scratch config is told by its directory name (fc_core.is_scratch), so the test suite's own hermetic config (compose-home-...) is never refused and tests may call main() for these commands.
The fake git of a test fails any git call, so a subprocess test of the refusal works only because the refusal comes before the project lookup.
Other commands that skip Linear silently under timed (route, quick, ask, decide, readiness) were not changed.
