---
title: "A hand-rebased stack leaves the project branch on the old base, and run moves it (#500)"
author: Reggie
date: 2026-11-28
branch: worktree-agent-a0d46cd654cbc2a6e
cost: { minutes: 30, tokens: 164630 }
id: l-98f022e7
scope: repo
status: active
src: agent
touches:
  - bin/fc_layers.py
  - bin/fc_run.py
  - bin/fc_implement.py
  - bin/compose.py
  - tests/test_chain_rebase.py
---

## Decided
- Cause: `git rebase --update-refs` skips a branch checked out in another worktree, and the project branch always is (the project worktree). The layers move onto the new base, the project branch stays on the old one, so `task_base` chains every `after:` task onto it and each ends `unchained`.
- `fc_layers.trunk_copy` finds the layers' rebased copy of the project branch's tip by author email, author date and subject. `fc_run.move_behind_stack` then runs `git reset --keep <copy>` before the stack linearize (and with `--no-stack`), says `moved`, and exits with that command when git refuses.
- It acts on the branch the worktree is on, not `--trunk`: `task_base` clones from that branch whatever `--trunk` says. Only the `--trunk` help changed.

## Tried and ruled out
- `git cherry` (patch-id) to find the copy: the rewritten base commits have other patches than their old copies, which is why the replay conflicts.
- A stop with the command and no move: costs the team lead a turn for a move that the reflog undoes.

## Watch out
- A project branch with a commit of its own that no layer holds has no copy of its tip: it is not moved and the old `unchained` stop shows.
- Every test that runs `run_tasks` on a faked git patches `move_behind_stack` beside `preflight`.
