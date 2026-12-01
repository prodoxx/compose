---
title: "park_slot must force its switch: a fixer's staged edit blocked the hand-back and crashed verify"
author: Reggie
date: 2026-12-01
branch: fix-512-park-dirty-slot
cost: { minutes: 4, tokens: 123961 }
id: l-07d83fda
scope: repo
status: active
src: agent
touches:
  - bin/fc_worktree.py#park_slot
  - bin/fc_sidetrees.py#release
---

## Decided
- park_slot forces its switch (`checkout --force --detach`): a fixer's staged edit to a file that differs on main made the plain checkout refuse, and the reset that would clear it came after.
- fc_sidetrees.release tries every verify slot, says a failure and never raises: it runs while verify's SystemExit is in flight, and a raise replaces the verdict. A failed slot stays leased; `at` stands it clean at the next lease.
- Every park_slot caller (release, fc_init.undo_worktree, fc_briefs test collection) already reset --hard right after, so none keeps work in a parked slot.
- fix_beside does not clean after a fix: `at` stands a side worktree clean and release hands it back, a third clean repeats them.

## Tried and ruled out
- Real git in a test: tests/hermetic.py fails any test that runs git, so tests fake fc_core.sh and assert the command order.
