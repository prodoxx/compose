---
title: "A lockfile task's green base run proves nothing: the clone sees the project worktree's node_modules (#536)"
author: Reggie
date: 2026-12-09
branch: fix-536-redo-green
cost: { minutes: 6, tokens: 111939 }
id: l-bd519441
scope: repo
status: active
src: agent
---

## Decided
A task clone lives in `<project worktree>/.compose/<project>/worktrees/<id>`, so node and bun walk up from it into the project worktree's `node_modules`, which `adopt_installs` filled from the first pass of a dependency task.
`base_state` gets `leaky`: a lockfile-naming task with a `node_modules` in the project worktree is never `already_green`, it is built.
A redo of a finished layer that ends without building (`already_green`, `broken_base`) gives its branch back, and `already_green` keeps the old passed result instead of writing a new one.
A stack run replaces the branch in `run_tasks` before `run_task` starts, so `run_task` finds the old tip in `refs/compose/replaced/` (`fc_layers.replaced_tip`).

## Tried and ruled out
Moving clones outside the project worktree: `worktrees/` is read by clean, pause, status and the hold code, and the path is recorded in results.
An empty `node_modules` in the clone: resolution still climbs past it.
Renaming the project worktree's `node_modules` for the base run: parallel tasks hold symlinks to it.
`install` in verify.json does not help: the clone's own install lacks the new package, so resolution still climbs.

## Watch out
A lockfile task whose dependency is truly in the base now runs an implementer on a green test instead of ending `already_green`.
