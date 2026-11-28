---
title: "compact/ is compose's own state, so timed does not flag it (#504)"
author: Reggie
date: 2026-11-28
branch: worktree-agent-ad080da5d697a6c2d
cost: { minutes: 19, tokens: 148652 }
id: l-c7c3358d
scope: repo
status: active
src: agent
touches:
  - bin/fc_core.py
  - tests/test_secrets.py
---

## Decided
- `compact` joined `CLI_OWN` in bin/fc_core.py. Every Stop hook of every compose-run Claude session writes pane state and in-flight markers there with `atomic_write`, so a long `compose timed`, verify or jev command saw the folder's mtime change and blamed the command.
- Code under test never writes the user's `compact/`: `fc_compactlog.state_dir` follows COMPOSE_CONFIG, and project code gets a scratch one. So the folder is safe to leave out of `home_state`, like `live` or `usage`.

## Tried and ruled out
- Journaling writes in subfolders of ~/.compose in `note_home_write`: the journal is keyed by file name and hash and `home_state` compares a folder by size and mtime, so a folder has no hash to match. A journal for folders would need a new design to protect a folder only compose writes.

## Watch out
- `pins/` and `reconcile/` in ~/.compose are folders too and are not in `CLI_OWN`; add one the same way if a timed command ever blames it for another session's write.
