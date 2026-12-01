---
title: "An interrupted run with every task finished reads as no run, and its marker stays (#507)"
author: Reggie
date: 2026-12-01
branch: fix-505-507-watch
cost: { minutes: 6, tokens: 136710 }
id: l-ff48083c
scope: repo
status: active
src: agent
touches:
  - bin/fc_tasks.py
  - bin/fc_status.py
  - bin/fc_watch.py
  - bin/fc_run.py
---

## Decided
- run_ended (fc_tasks) says "interrupted" only while fc_tasks.run_left is not empty: the tasks of the marker that task_finished (resume's own rule, with its redo and since) does not count. Watch --now, the watch's run=ended line, status and the digest all read run_ended, so none of them needs its own check.
- The marker results/run.json is not deleted by watch or status. Only `compose resume` deletes it. A read that deleted it could remove the marker of a run another process had just started, and a read-only command should not write.
- A crashed marker (no interrupted flag) is untouched: it still says CRASHED whatever its tasks say, since the process died unexpectedly and the log is worth a look.

## Watch out
- run_left reads tasks.json and one result file per task, once per watch snapshot while a dead interrupted marker exists. It is cheap, but do not call it per task.
- A marker whose task ids are not in tasks.json (no sync) has nothing left, so it reads as no run; resume says "nothing left to run" for the same case.
- `run=ended passed=N/M` counts only passed, already_green and merged, so a hand_done task reads as not passed in that line. Not changed here.
