---
title: clean kills a Rex session only when compose made it for the project and nothing else lives in it
author: Reggie
date: 2026-12-09
branch: fix-549-clean-rex
cost: { minutes: 5, tokens: 111939 }
id: l-09e9e1ba
scope: repo
status: active
src: agent
touches:
  - tests/test_modules.py
---

## Decided
- results/rex.json carries `made: true` when fc_rex.space created the session. Only a made session is named back (find_space, restore_names) and only a made session can be killed (fc_rex.space_is). A session found by its label is the project's to use, never to rename or kill: it may be the session the engineering managers of several projects run in (#549).
- fc_rex.space_is also refuses a session that holds a manager pane, the block clean runs in (REX_BLOCK, my_session) or another project's agent (fc_rex.kept_windows). A record without the flag (written before) never kills.
- fc_fleet.project_tabs asks a backend that has project_tabs: in a session compose did not make, only windows holding the project's agents; fc_clean.close_space then closes those windows and leaves the session, as the herdr path does with close_tab.
- agent_name and agent_id moved to fc_host (fc_herdr keeps them under the same names) because fc_rex ranks below fc_herdr and tests/test_modules.py forbids the import.

## Tried and ruled out
- Keeping the label check as the guard: find_space names the kept session back to the slug first, so the check always passed.

## Watch out
- A made session from before the flag is never killed by clean, so it stays after the project is cleaned; close it by hand or `rex kill` it.
