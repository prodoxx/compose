---
title: "linear create starts an issue in Todo, and sync never dropped a Triage task"
author: Reggie
date: 2026-12-01
branch: fix-518-513-linear-states
cost: { minutes: 10, tokens: 154033 }
id: l-2a900b9d
scope: repo
status: active
src: agent
touches:
  - "bin/fc_states.py#starting"
  - "bin/fc_linear_cmd.py#verb_create"
---

## Decided
- `compose linear create` with no --state puts the issue in the team's Todo (the workspace's own name for it, through linear_states), else Backlog, else leaves the team's default.
  This is fc_states.starting on the team's states as read, so Jobscan's Ready for Dev is found under the name Todo.
  SKILL.md 0j already said everything compose creates is in Todo or Backlog.
- Nothing in sync drops a task by state.
  Checked read-only against the jobscan workspace: Linear's `children` connection, with compose's own LINEAR_CHILDREN query, returns children in the Triage state (type `triage`), and sync_tasks lists such an issue with Triage in the state column.

## Tried and ruled out
- Making sync "read" a Triage task differently: it already lists it, so there is nothing to add.
- Choosing a state by type `unstarted` when no Todo is named: Planning and "Design in progress" are unstarted too, so a type pick would guess.

## Watch out
- Why JOB-1937 was missing from the 34 tasks in the #513 report is not explained.
  Not a state filter.
  Open candidates: a story-scoped project (linear.json `stories`) whose list did not hold the task's parent, or Linear returning children a moment late.
  Run `compose linear get <id>` for the parent and the state before blaming Triage again.
- fc_linear_cmd.py sits at 600 of 600 lines.
