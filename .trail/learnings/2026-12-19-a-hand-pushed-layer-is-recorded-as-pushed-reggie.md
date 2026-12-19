---
title: "A layer pushed by hand at the tip compose built is recorded as pushed, and #522 and #625 did not reproduce (#624, #522, #625)"
author: Reggie
date: 2026-12-19
branch: worktree-agent-a65888c7a81281f33
cost: { minutes: 60, tokens: 400000 }
scope: repo
status: active
src: agent
touches:
  - bin/fc_drift.py
  - bin/fc_stack.py
  - bin/fc_layers.py
  - bin/fc_crewbrief.py
  - bin/fc_crew.py
  - bin/fc_core.py
  - bin/fc_linearapi.py
---

## Decided
- #624 reproduced with real git: a layer pushed by hand at its built tip left no `pushed` in layer-heads.json, so `pushed_base` read "" and a stack with its base behind the upstream built on the newer one (the #602 guard never held).
  `fc_drift.follow_pushed`, called at the top of `register_stack`, records a layer as pushed when `git ls-remote` shows its head at the tip compose built.
  A head at any other commit is `pushed_over`'s to judge, and an offline origin records nothing.
- `conflicts with main in no file git names` is git refusing a pick over a file the stack worktree holds (an untracked file in the way, a tracked one a check modified).
  Reproduced with real git; the message now names those files (`git status --porcelain` after the abort) and says to commit or remove them.
  What put them there in the reporter's run is not known.
- #625 did not reproduce: every `--repo` form (relative, absolute, trailing slash, main checkout, worktree, a path inside the project, another repo, a folder that is no repo) ran `crew start` to the host calls.
  What depends on where the command runs is a relative `--brief`: a lone path that was no file there became the brief text, and a `--cwd` that is no folder went on to the host.
  Both exit now naming the path and the folder looked from, and `--repo` expands a `~` the shell left alone.
- #522 did not reproduce: a fake Linear over HTTP with two workspace keys, through the real CLI in every argument order, gave the same answer with and without `--any-project`.
  The active workspace is machine-wide, so a key of another Linear workspace reads as a missing issue; a failed issue read now asks `viewer.organization.urlKey` and names it against the workspace in the repo's linear.json project url.

## Tried and ruled out
- `git reset --hard && git clean -fd` of the stack worktree before the build: `compose top` lends that worktree for manual testing, so an edit there may be a person's.

## Watch out
- Running `compose crew start` from a test script outside a host with the real `rex` or `herdr` on PATH starts a real pane: put a failing fake `rex` and `herdr` first on PATH and clear the REX_* and HERDR_* variables.
