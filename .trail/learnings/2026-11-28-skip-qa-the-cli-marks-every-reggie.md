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

- Backfill, at the product owner's word: an old ticket gets the label when compose next checks it, not in a one-off sweep. Tasks: every Ready refresh (linear_mark_ready, after sync, roll-ups, clean, `compose ready`, the delivery reconcile) adds it to each task under the feature's stories that lacks it. It reads tasks it already reads, so it costs one write per task, once. An issue there is one with a compose block or an always label; canceled ones are left.
- Stories: the planner adds `--skip-qa` to a story it checks that needs it, and a reconcile sheet takes `skip_qa` on a kept or new story. Apply never makes the label: a team without it skips the action.

- Which labels always take Skip QA is set per workspace, at the product owner's word: `linear_skip_qa` in ~/.compose/config.json, `{"label": "Skip QA", "always": ["Type > Tech Task", "Type > Design Task", "Task"]}`, defaults `Skip QA` and `["Task"]`. A task may be `Type > Tech Task` or `Type > Design Task`, not a Task label. Per workspace, like linear_states, because labels belong to the Linear workspace, not the repo.
- The backfill checks every issue it reads (stories and their children), not only a story's children: an always label can sit on a story-level issue.
- Jobscan's workspace is set to Tech Task, Design Task and Task (both teams keep these and Skip QA, read live 2026-11-29). Spike was left out: it is the owner's call.

## Tried and ruled out
- A one-off sweep command over every ticket: stories need judgment, so it would be a reconcile anyway, and tasks are covered where compose already reads them.

## Watch out
- fc_linear_cmd.py sits at 598 and fc_linear.py at 592 of 600 lines; the logic is in fc_labels and fc_tasks (fc_labels ranks below fc_tasks, so it cannot read TASK_BLOCK).
- Live check 2026-11-29: Linear takes the `or:` label filter the Ready read now uses; both Jobscan teams keep `Skip QA`.

In the code: bin/fc_labels.py (SKIP_QA, skip_qa_label, is_task, qa_mark), bin/fc_tasks.py qa_missing, bin/fc_linear.py linear_mark_ready, bin/fc_reconcile.py (skip_qa, the skip-qa action), sections/0k.md, bin/fc_linear_cmd.py (with_qa, state_and_labels, label_changes), bin/fc_planner_brief.py step 3, docs/cli.md.
- The Ready root read takes the label name as `$qa`, so every caller of LINEAR_READY_ROOT/ROOTS passes it; a null there would match any label and lose Ready.
- The backfill writes the whole label list, then adds the label to the node in memory, because the Ready write that follows in the same pass sends the whole list too.
