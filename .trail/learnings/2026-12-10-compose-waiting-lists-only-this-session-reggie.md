---
title: "compose waiting lists only this session's projects and counts the others"
author: Reggie
date: 2026-12-10
branch: main
cost: { minutes: 1, tokens: 1248 }
id: l-59b3b548
scope: repo
status: active
src: agent
touches:
  - bin/fc_waiting.py
  - docs/cli.md
  - tests/test_waiting.py
---

## Decided
- Plain `compose waiting` lists only the projects whose manager record names this session (all of them outside a terminal host). Items of projects another session manages are not listed; one last line counts them and names the projects.
- Why: the product owner runs one manager session per pane, and a manager relays what `compose waiting` prints as "Waiting on you". Listing every session's items made each pane repeat asks it does not own, which the product owner rejected.
- The count line keeps a pane that manages nothing from being told only "nothing waits".

## Tried and ruled out
- Listing every project of the repo, other sessions' items marked `[managed by session <id>]` (#559): managers passed those items on as their own asks.

## Watch out
- `--project <slug>` still lists a project another session manages, marked with its manager, and `ack` / `waiting no` still find an item in any project.

In the code: bin/fc_waiting.py cmd_waiting; tests/test_waiting.py test_another_sessions_items_are_counted_not_listed; docs/cli.md waiting row.
