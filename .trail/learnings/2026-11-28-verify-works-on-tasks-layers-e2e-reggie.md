---
title: "Verify works on tasks, layers, e2e shards and fixers side by side, at one width"
author: Reggie
date: 2026-11-28
branch: main
cost: { minutes: 1, tokens: 5166 }
id: l-62e67429
scope: repo
status: active
src: agent
touches:
  - tests/hermetic.py
  - bin/fc_fanout.py
  - bin/fc_sidetrees.py
  - bin/fc_fixround.py
  - bin/fc_verify.py
  - bin/fc_e2e.py
  - bin/fc_layergate.py
  - bin/fc_review.py
  - docs/verify.md
---

## Decided
- A verify of a long stack was slow because one process walked it one task, one layer, one e2e case and one fixer at a time. In ~/.compose/history.jsonl a round's stages took 3 to 7 minutes of an 18 to 32 minute verify; the rest was the per-task Linear and Jev sweeps and, since #456, the per-layer checks.
- One width, `verify_parallel` (verify --parallel, verify.json, the config, then `parallel`, then 6), reaches every one of those loops through one helper, so a new per-task loop becomes wide by calling it. It is a process global that only `verify` and `stack --submit` set: every other caller of the same code keeps its plain loop.
- Anything that writes or runs a checkout gets a side worktree of its own (a copy of the CLI's worktree, leased for the verify, handed back at its end). Sharing one worktree by claim was ruled out: two dev servers in one directory fight over build output, and a fixer's half-written file fails another's check.
- Fixers are dealt findings by group (a task's review and acceptance findings, the failed checks, the failed e2e cases, the design mismatches), each fix is judged alone against its own group's part of the report, then carried to the stack top as a patch, one commit each, in the groups' order. A patch that no longer applies is left out whole and its findings come up again; plain `git apply --index`, never `--3way`, so nothing is ever half applied.
- A case that fails in an e2e shard is not a verdict: it runs again alone after the shards, and only that run counts. This is what makes shards safe by default for cases that share one database.
- Reggie, Nov 29, from his own runs: Opus as the default for a verify is much better, and Fable should jump in for fixes only once it is stuck after a time, as the last resort. So Opus reviews and takes every fix round by default (`models.review`, `models.fix`), and Fable (`models.fix_last_resort`) takes a round only when stuck: `fix_stuck_minutes` (20) after the first fix round began, or one last round when the `--fix` rounds are spent. My reading, not his words: "verify" covers the review as well as the fixes, and "stuck" covers spent rounds as well as the time.
- A fix round no longer steps up a tier by itself: the default tiers put Fable right above Opus, so stepping would have made Fable the second try.
- A diff over 150000 characters used to be reviewed up to the cut and no further. It now goes to reviewers in packs of whole files, and each pack's plan lists the tasks that own its files first (the plan is cut at 15000 characters).

## Tried and ruled out
- Tests on real git repositories: tests/hermetic.py puts a fake git on PATH and fails any test that calls it. The git mechanics (lease, stand, patch, apply, release) were proven by a real `compose verify` on a scratch project instead.
- Refusing to shard when the CLI's worktree is dirty: only check leftovers make it dirty, and it silently cost the whole speed-up. The run again alone covers a case that needed a leftover.
- One fixer per failed check or per failed e2e case: several of those mostly share one cause, and two fixers on one cause fix it twice.

## Watch out
- A fix still commits on the top layer only, so a fixer's change to a lower layer's file is rejected and a finding there is held for the team lead (#321). On a long stack that rule, not the model, is what most fix rounds run into. Landing a fix on the task branch that owns the file and restacking above it is the next lever for fewer rounds; it was left alone here because it rewrites layers a reviewer may already have.
- A test that passes a mock.Mock as verify's arguments must set `parallel=None`: a Mock attribute is not a width.
- To run a real verify without Linear or OpenRouter: a scratch COMPOSE_CONFIG with `{"models": {"fix": "claude:claude-haiku-5-5"}}`, `kind: hand` tasks fed by `sync --stdin`, verify.json with `review` and `jev_acceptance` false, and e2e `driver` cases. Run it with HERDR_ENV unset, or `init` opens a tab in the person's herdr. Give verify.json resolved paths (/private/tmp, not /tmp), or the paths are not moved to the stack worktree.
- On this machine `bp launch about:blank --headless` picked full Chrome 156, where a tab from `bp open` stayed on about:blank and `bp eval` on the first tab hung; launched with a URL it picked the headless shell and worked. Not looked into further.

In the code: bin/fc_fanout.py (width, widen, each), bin/fc_sidetrees.py (lease, at, patch, apply, release), bin/fc_fixround.py (Finding, found, fix_groups, group_report, fix_model, fix_prompt, fixer_turn), bin/fc_verify.py (fix_in, fix_beside, review_plan), bin/fc_e2e.py (shard_count, deal, places, e2e_stage), bin/fc_layergate.py (layer_refusals), bin/fc_review.py (diff_packs, review_packs), docs/verify.md "Side by side".
