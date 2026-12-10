---
title: "A story's criteria are traced to its tasks by covers: (#555)"
author: Reggie
date: 2026-12-10
branch: worktree-agent-ade2667b376c2a869
cost: { minutes: 18, tokens: 344955 }
id: l-9f2fc531
scope: repo
status: active
src: agent
touches:
  - bin/fc_config.py
  - bin/fc_defaults.py
  - bin/fc_tiers.py
  - docs/config.md
  - docs/workspaces.md
  - tests/test_defaults.py
  - tests/test_tiers.py
  - SKILL.md
  - bin/compose.py
  - bin/fc_briefs.py
---

## Decided
- A task's compose block names the story criteria it builds: `covers: AC1, AC3`. A criterion's number is its own `AC<n>` label, else its place under `## Acceptance criteria`. bin/fc_ac.py holds the one trace that spec-check, `compose tasks` (the AC map) and the roll-up (fc_ac.hold, called at every rollup_state of a story) read.
- A story whose tasks all lack `covers:` fails spec-check with the line to add, but the roll-up does not hold it: held there would strand every story made before the key. The roll-up holds only once some task names a criterion and another criterion has none.
- The roll-up holds at In Progress and names the criterion; LINEAR_ISSUE's children now carry description for it.

## Ruled out
- Model matching of criteria to tasks: a planner-written key is checkable and cheap.
- Verify's acceptance at the stack tip as a roll-up input (the issue's last bullet): not done here, it needs the verdict at roll-up time.

## Watch out
- bin/fc_linear.py is at the 600-line limit: new roll-up logic goes in fc_ac.py. Test fixtures that make a story with tasks need `covers:` (tests/test_spec_check.py task() defaults to AC1).
