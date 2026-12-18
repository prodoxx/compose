---
title: "A redo dropped a kept layer's commit when a rebuilt layer had been set aside at that layer's tip"
author: Reggie
date: 2026-12-18
branch: worktree-agent-ac5b21fb1470a2bc6
id: l-605a1c0d
scope: repo
status: active
src: agent
touches:
  - bin/fc_layers.py#_linearize
---

## Decided
- A layer's own tip is never one of its "stale" old bases in _linearize: a replaced layer that stood at the same tip (it added nothing of its own, so its branch was the layer below) made the kept layer replay nothing and reset to the trunk, which left its commit on no branch (#605).
- The first key of `own` (rev-list --topo-order, newest first) is the layer's tip, so no extra git call is needed.

## Tried and ruled out
- The reporter saw "merged, kept" for the layer: that is how `status` reads a branch left at the trunk tip, not a state the redo set. The loss came from the chain rebase before any task started.
