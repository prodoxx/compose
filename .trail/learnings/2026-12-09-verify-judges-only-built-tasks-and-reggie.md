---
title: "Verify judges only built tasks, and a fix round may not put back what an earlier round removed (#532)"
author: Reggie
date: 2026-12-09
branch: fix-532-verify-scope
cost: { minutes: 10, tokens: 122716 }
id: l-0c0d8e75
scope: repo
status: active
src: agent
---

## Decided
- A task is built (fc_tasks.built) when results/<id>.json has any status but held or blocked_by_..., or Linear has it Done, or it is a design task. fc_tasks.built_tasks(proj, tasks=None) is what verify's acceptance, sufficiency, design judge, review plan, fix groups, fix_tests, wrong_layer and held findings read instead of load_tasks. A failed task counts as built on purpose: its branch is in the stack and its criteria should show as unmet.
- Built is read from result files, not from git: --no-merged=HEAD lists no task branch from the stack worktree (see the 2026-11-22 learning), and tests may not run git.
- cmd_verify says `verify skip  N task(s) not built ...` and drops them before depth_config, so a held task's test: no longer lands in the checks or sets the depth.
- The undo guard rejects only a round that adds back a line an earlier committed round removed (same file, words joined by one space, lines of 8+ characters). A round that rewrites a line an earlier round added is refining it and stays allowed. Fixers are also told the earlier rounds' removed and added lines (fc_fixround.earlier_note). The memory (`made`) is filled from `git diff head HEAD` after each round that committed, in the lone and the beside path alike.

## Tried and ruled out
- Rejecting both directions (also a round that removes a line an earlier round added): it would stop a fixer finishing an earlier incomplete fix.
- A --only option for verify: the scope follows what was built, nothing to name.

## Watch out
- Every test fixture that syncs tasks and then runs acceptance, design or fix code must now write a passed result per task (tests/tasks_kit.write_tasks). A run test (cmd_run) skips a finished task, so a fixture shared between the two needs the result removed for the run part.
- A restore that is legitimate (a move of code inside a file) is rejected too; the message names the line.
