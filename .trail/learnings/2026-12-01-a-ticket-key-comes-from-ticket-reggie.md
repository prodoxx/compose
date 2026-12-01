---
title: "A ticket key comes from ticket_key first, and a key after a folder in the branch is not read (#526)"
author: Reggie
date: 2026-12-01
branch: fix-525-526-branch-key
cost: { minutes: 7, tokens: 214674 }
id: l-89a5dcfe
scope: repo
status: active
src: agent
touches:
  - README.md
  - bin/fc_init.py
  - docs/cli.md
  - sections/0a.md
  - tests/test_epic.py
  - bin/fc_implement.py
  - bin/fc_layers.py
  - bin/fc_prove.py
  - bin/fc_ship.py
  - bin/fc_sidetrees.py
---

## Decided
- `verify.json` `ticket_key`, set by `compose init --key <KEY>` (new project, or an existing one the way `--branch` is), is read first by `fc_stack.title_prefix`; the project branch's leading `KEY-` rule stays as the fallback. Compose still adds the key and a `pr/<layer>.md` title that carries one is still refused.
- A key after a folder (`feat/JOB-2107-x`) is not read from the branch. The default branch is `compose/<name>`, so a folder-tolerant rule would read every project named like `step-2-foo` as `STEP-2:` in all its PR titles, with no way to see why. `--key` is the explicit way.
- `--key` is checked (letters and digits, a dash, a number) and upper-cased before anything is created. Docs say "ticket key", never "Jira key".

## Tried and ruled out
- Taking the key from the feature's Linear issue: a project without Linear would still need the flag, and the issue key is not always the one the team wants in titles.

## Watch out
- `init` cannot clear a `ticket_key`; edit verify.json.
