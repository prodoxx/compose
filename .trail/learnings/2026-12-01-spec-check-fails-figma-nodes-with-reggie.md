---
title: spec-check fails figma_nodes with no Figma file
author: Reggie
date: 2026-12-01
branch: fix-523-spec-check-figma-file
cost: { minutes: 5, tokens: 194467 }
id: l-832b83e1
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
- spec-check fails a code task with `figma_nodes:` when fc_framelink.node_file finds no file (no `figma:` line, no stored file in linear.json), by fc_framelink.no_file, the rule `run` stops on. The wording is fc_framelink.NO_FILE and NO_FILE_FIX, shared with run's stop (fc_designmatch.task_docs) and its start note (stored_file_notes), so the three cannot drift.
- spec_check takes the project dir as `proj`; `--stdin` names no project, so it passes None and skips the check: a stored file cannot be seen, and failing would be wrong for a project that has one.
- `compose tasks` prints a WARNING for the same tasks and does not exit 1: it already warns on gaps spec-check fails (too big, shared files) and exits 1 only for the serial chain.

## Watch out
- A story's or feature's `figma:` is never inherited by its tasks, so only the task's own line or the project file counts.
