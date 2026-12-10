---
title: "The hand test is a driver and a QA on one browser, and the QA only watches through bp record"
author: Reggie
date: 2026-12-09
branch: main
cost: { minutes: 4, tokens: 137818 }
id: l-407ab85b
scope: repo
status: active
src: agent
touches:
  - SKILL.md
  - bin/compose.py
  - bin/fc_buildgos.py
  - bin/fc_decide.py
  - bin/fc_waiting.py
  - docs/cli.md
  - sections/0b.md
  - sections/0h.md
  - sections/3b.md
  - tests/test_build_go.py
---

## Decided
- The hand test at the tip runs as two teammates started together by `compose handtest`: `handtest` drives the browser as a user would, `handtest-qa` watches, judges each acceptance criterion, writes the findings, and sends the driver edge cases one at a time with `compose crew prompt --role handtest "qa: ..."`.
- The product owner used to watch recordings of a single hand tester and report the bugs back; the QA teammate takes that job.
- Both share one BP_PORT and one run folder `results/handtest/<time>/` (steps.md by the driver, findings.md and frames/ by the QA), printed into both briefs by the one command so they cannot disagree.
- QA starts first so it has listed the criteria before the driver's app is up.

## Watch out
- The QA must never run a bp command that works in a tab (snap, text, form, shot, eval, click): each brings its tab to the front and fights the driver. `bp record` attaches and captures without activating, so it is the QA's only eye on the screen, besides `compose crew read` of the driver's pane.
- `bp record` used to follow one tab (the longest matching URL) and missed every tab opened later (issue 556). It now captures every matching page tab on its own, never activates one, and names the tab in each `index.md` line.

In the code: bin/fc_briefs.py `HANDTEST_DRIVER_BRIEF`, `HANDTEST_QA_BRIEF`, `cmd_handtest`; sections/6b.md; tests/test_groundwork.py `HandTest`.
