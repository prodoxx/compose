---
title: "init --branch keeps the task prefix, and a passed task with no branch still reads merged (#525)"
author: Reggie
date: 2026-12-01
branch: fix-525-526-branch-key
cost: { minutes: 5, tokens: 200647 }
id: l-98c5165a
scope: repo
status: active
src: agent
touches:
  - bin/fc_implement.py
  - bin/fc_layers.py
  - bin/fc_prove.py
  - bin/fc_ship.py
  - bin/fc_sidetrees.py
  - bin/fc_stack.py
  - bin/fc_stackhold.py
  - bin/fc_status.py
  - bin/fc_verify.py
  - bin/fc_worktree.py
---

## Decided
- A task branch is named from the project branch (`task_prefix`, else `<branch>-`), so `init --branch` on a project with task, test-writer or layer branches records the old prefix as `task_prefix` first (`fc_init.kept_names`). Tasks keep their names; `own_branches`, `status` and `stack` read the same branches before and after. A project with none of those branches follows its new name.
- Reproduced with the real `cmd_init` (only `check_deps` mocked) on a throwaway git repo: before the fix `own_branches` went from 2 to 0 and the task state from `passed` to `merged`.

## Tried and ruled out
- `branch missing` instead of `merged` for a passed task with no branch (`fc_status.task_state`): a squash merge followed by `compose clean` deletes the branch for good, and the result file records no tip sha, so git cannot tell that from a lost name. Left as it was; test_status pins it.
- Renaming the task branches to the new prefix: rewrites refs, results, layers.json and gh stack state for no gain over recording the prefix.

## Watch out
- A project already renamed before this fix has no `task_prefix`; set `task_prefix` in its verify.json to the old `<branch>-` by hand (or rename the branch back).
