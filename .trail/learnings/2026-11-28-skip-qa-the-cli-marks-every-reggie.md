---
title: "Skip QA: the CLI marks every task, the planner marks a story with --skip-qa"
author: Reggie
date: 2026-11-28
branch: main
cost: { minutes: 4, tokens: 112353 }
id: l-ae5faeee
scope: repo
status: active
src: agent
touches:
  - bin/compose.py
  - bin/fc_config.py
  - bin/fc_labels.py
  - bin/fc_linear_cmd.py
  - docs/config.md
  - docs/verify.md
  - tests/test_fixers.py
  - tests/test_linear_cmd.py
  - tests/test_repolist.py
  - bin/fc_fixround.py
---

## Decided
- Work that a team's manual testers (people who are not technical, using the app as a user would) have nothing to test in carries the team's `Skip QA` label, only when the team keeps one (matched by name, any case). A team without it sees no change.
- Tasks get it from the CLI by itself, on `compose linear create` and `update --label`, so no planner can forget it. A task is a resolved label named Task, or the label the `types` map writes a task as (`Type > Tech Task`).
- Stories need judgment (backend only, infra, tooling, a migration, a Figma design), so the planner passes `--skip-qa` on create, or `update <story> --skip-qa` for a story that exists. The planner brief's step 3 says so.
- A flag instead of `--label "Skip QA"`: a missing label makes `--label` exit, and the planner would have to read the team's labels first. `--skip-qa` on a team without the label prints a note and creates the issue anyway.

## Tried and ruled out
- Marking in reconcile's new tickets: it creates only Epic, Feature and Story, as needs-shaping, so the planner judges them later.

## Watch out
- fc_linear_cmd.py sits at 598 of 600 lines; the logic is in fc_labels.qa_mark.

In the code: bin/fc_labels.py (SKIP_QA, is_task, qa_mark), bin/fc_linear_cmd.py (with_qa, state_and_labels, label_changes), bin/fc_planner_brief.py step 3, docs/cli.md.
