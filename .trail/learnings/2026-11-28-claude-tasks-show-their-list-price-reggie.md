---
title: "Claude tasks show their list price, and a model on no tier shows as other"
author: Reggie
date: 2026-11-28
branch: worktree-agent-a9c7b0f6d9a036989
cost: { minutes: 26, tokens: 166430 }
id: l-ee66f3ac
scope: repo
status: active
src: agent
touches:
  - bin/fc_planner_brief.py
  - docs/cli.md
  - tests/test_linear_cmd.py
  - tests/test_cost.py
---

## Decided
- A Claude Code task or call on the subscription records `cost` 0.0 on purpose and its list price in `reference_cost` (the ledger's `reference`). Every place that prints a cost goes through `fc_core.money(cost, reference)`: `$x` paid, `~$x` list price when nothing was paid, both when a task had both. The history task, run-end and verify-end lines carry `reference_cost` so `retro --history` has dollars to sum. Lines written before #501 have none and still read $0.
- A teammate's dollars come from `fc_cost.priced(row)` (tokens times `PRICES`), shown in `compose cost` and the `status` cost line. `fc_cost.ref_dollars` lives there now, not in `fc_tierspend`.
- A model on no tier lands in an `other` row of the tier spend and is never dropped. It is not counted against the frontier limit.
- `claude:claude-fable-5-2` is priced like fable-5-1 (10, 50, 12.50, 0.25). That is an assumption, not a published price: a user's `prices` entry wins.

## Tried and ruled out
- Adding `claude:claude-fable-5-2` to the default `frontier` tier. `apply_config` builds EFFORTS from the tiers first, so the tier's `high` would beat the last resort's `medium` (`EFFORTS.setdefault`), and `tier_of` would change `fallback_for` for it.

## Watch out
- tests/test_cost.py imports `fc_cost` before it reloads the `fc_*` modules, so `fc_cost` keeps the first `fc_config`: patch prices through `fc_cost.fc_config.PRICES`, not `fc.fc_config.PRICES`.
