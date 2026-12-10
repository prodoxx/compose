---
title: "A session or space found by its label is the project's only when its blocks run in the project's repo"
author: Reggie
date: 2026-12-10
branch: worktree-agent-a30035290ee430f52
cost: { minutes: 4, tokens: 31959 }
id: l-1047c4d2
scope: repo
status: active
src: agent
touches:
  - bin/fc_rex.py
  - bin/fc_hc.py
  - bin/fc_core.py
---

## Decided
- A slug is unique per repo only, and agent names carry the slug alone, so the identity is fixed where a project adopts a space: fc_rex.find_space takes a session found by its label only when one of its blocks runs in the project's repo (fc_rex.in_repo: `block call process` cwd, fc_core.same_repo), and fc_hc.find_space only when the space's folder is in that repo (#554).
- Everything downstream (project_tabs, kept_windows, close_background, live_crew, standing_in, crew start's project_space check) works on the found space, so one fix there stops clean --abandon from closing another repo's windows and agents; they did not need a repo check of their own.
- herdr needed nothing: its space is found by the project worktree's path.
- A session that says nothing of where its blocks run is not taken: compose then makes the project's own session.

## Tried and ruled out
- Refusing a duplicate slug at `init`: compose keeps no list of projects across repos (all_projects reads one repo), so there is nothing reliable to check against; with the identity fixed two repos may share a slug.

## Watch out
- A results/rex.json written before this fix may still name another repo's session; delete it by hand.
