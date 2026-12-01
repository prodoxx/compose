---
title: "Two compose processes in one stack worktree take turns on a flock, not a refusal"
author: Reggie
date: 2026-12-01
branch: fix-514-510-stack
cost: { minutes: 9, tokens: 143777 }
id: l-d54f5a03
scope: repo
status: active
src: agent
touches:
  - bin/fc_stackhold.py
  - bin/fc_worktree.py
  - bin/fc_stack.py
  - bin/fc_layers.py
  - bin/fc_implement.py
  - bin/fc_status.py
  - bin/fc_ship.py
  - bin/fc_verify.py
  - bin/fc_prove.py
  - tests/test_stack_hold.py
  - docs/cli.md
---

## Decided
- The project's stack worktree is one checkout. Two compose processes in it died on git's index.lock or, worse, built a layer on a moved checkout (`the layers differ from ...` and `does not apply on layer 6`, both false). Two real `compose stack` on a throwaway repo failed in 6 of 6 rounds.
- `fc_stackhold.stack_hold(proj, doing)` (its own module, `bin/fc_stackhold.py`) is a flock on `<project>/results/stack.lock`, nested per process and keyed by the resolved path. Everything that checks out, rebases or cherry-picks in that worktree takes it: `register_stack` (decorator `holding_stack`), `linearize`, `stack_worktree`, `top`, `land`, the stand-up in verify and prove. The second process says `stack  wait  <what the holder does>` and goes on when it ends. A dead holder frees it, so nothing is cleared by hand.
- `stack` does not refuse while a run is alive: the lock already lets the run finish registering first, and a preview mid-run is a real use.
- No index.lock retry in `fc_core.sh`: compose's own processes cannot collide now, and a retry cannot fix a layer built on a moved checkout.

## Tried and ruled out
- A live file for `stack` so `run` refuses: it would fail the run after its work is done, the crash being fixed.
- Locking inside `stack_worktree` alone: it returns before the caller works in the checkout.

## Watch out
- A new path that runs git in the stack worktree must call `stack_hold` before its first checkout. Never open the lock file twice in one process: a flock is per open file and the second open waits for the first.
- `land` holds it while it waits on required checks, so a `stack` or `run` started meanwhile waits that long.
- `prove` writes no live file and `compose clean` takes no lock; both were left alone.
