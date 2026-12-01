---
title: A branch held by another worktree stops verify with a line naming it
author: Reggie
date: 2026-12-01
branch: fix-524-verify-top-branch-held
cost: { minutes: 12, tokens: 212061 }
id: l-5a5d356d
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
A branch another worktree holds is named, never moved: verify_root, prove_root (prove --only) and the chain rebase in fc_layers stop with one line from fc_layers.held_stop, built on fc_worktree.branch_holder (git worktree list --porcelain). The holder may have edits, so compose never detaches or removes it.

## Tried and ruled out
Detaching the holding worktree so the checkout succeeds: it can hold someone else edits.

## Watch out
fc_worktree.py is at exactly 600 lines, the module limit in tests/test_modules.py: a new helper there needs room made first, or goes in another module.
A branch cut on top of the previous one (not on the trunk) needs no rebase, so a held layer only crashes linearize when it is cut from the trunk or a lower layer; a held top crashes verify_root either way.
