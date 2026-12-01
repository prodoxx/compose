---
title: "A wait on the product owner holds only the action it gates, never the rest of the work"
author: Reggie
date: 2026-11-30
branch: main
cost: { minutes: 6, tokens: 134561 }
id: l-233a7a9a
scope: repo
status: active
src: agent
touches:
  - bin/fc_crew.py
  - bin/fc_watch.py
  - bin/fc_ask.py
  - sections/0h.md
  - SKILL.md
---

## Decided
- A never-set stop (force push, push, money) or any question to the product owner holds only the one action it gates.
  The team lead keeps its other tasks moving, and the engineering manager keeps other projects moving and starts what is ready.
- The team lead's `needs-user` ends with the same `parallel:` clause as its `working` reports.
  Only `parallel: none because <reason>` silences the watch's stall rules; any other needs-user with work pending still raises `stall=quiet`, and one with no clause raises `stall=serial`.
- Under away or yolo, `event ready=` is started by the engineering manager at once, not announced as `can start now` and left waiting.
- A standing go the product owner gives in their own words in the session ("permission to force push as long as this session runs") lifts that item within its scope, recorded once with `compose decide --quote`.

## Tried and ruled out
- Leaving the old rule, where any teammate's needs-user silenced every stall rule: a yolo session sat waiting for a force-push go while the web app project could have run in parallel, and nothing nudged it.

## Watch out
- The needs-user 300-character limit does not count the `parallel:` clause, so the clause never pushes a question over the limit.

In the code: bin/fc_watch.py watch_stalls (`waiting`), bin/fc_crew.py waits_on_all and the team lead's parallel_rule, bin/fc_ask.py PARALLEL_TAIL, sections/0h.md never-set and ready paragraphs, SKILL.md parallelize rule.
