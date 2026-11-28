---
title: crew restart replaces a team lead whose tab already closed after done
author: Reggie
date: 2026-11-28
branch: worktree-agent-af8231005426b682a
cost: { minutes: 25, tokens: 151954 }
id: l-f1d923f7
scope: repo
status: active
src: agent
touches:
  - bin/fc_lead.py
  - bin/fc_crew.py
  - bin/compose.py
  - docs/herdr.md
  - sections/0h.md
  - tests/test_lead.py
---

## Decided
- `crew restart --role orchestrator` no longer exits with `no live team lead` when the lead's tab is closed (its `done` closes the tab, so the engineering manager meets this when it asks a lead to report done before a model switch). It runs the same gaps check, keeps the first brief, builds the takeover brief and starts the fresh lead; it only skips closing a tab. It still refuses when no record of a lead exists.
- `fc_crew.scratch_dir` takes a string project as well as a Path, so `first_brief_path` and `handoff_path` no longer crash when a hand-written snippet passes a string.

## Tried and ruled out
- Making the exit line name a command that does both steps: the restart already does them, so the dead end itself was removed instead.

## Watch out
- A hand-built restart with an empty `first` path writes the old brief into the current directory (`cp file ""` exits 0 and copies there), which then fails `compose run` preflight as an uncommitted file in the project worktree root.
- `fc_lead.verdict` (the factory's boundary check) still answers "keep" for a closed lead, so the factory does not restart a closed lead by itself; only the manual `crew restart` handles it.
