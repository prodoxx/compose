---
title: "init ignores trail's folder but not its learnings, and decides what .gitignore lacks by its rules"
author: Reggie
date: 2026-12-18
branch: main
scope: repo
status: active
src: agent
touches:
  - bin/fc_worktree.py
  - bin/fc_init.py
  - tests/test_trail_setup.py
---

## Decided
`.trail/` is ignored as `.trail/*` with `!.trail/learnings/`, in info/exclude and in a `.gitignore` that has no rule about it (fc_worktree.TRAIL_RULES), so a new learning shows in `git status` and is committed with the change.
A `.gitignore` that already has any rule about graft, `.trail` or `.compose` (a `.trail/*` line, a `!` exception) is left alone, so init makes no commit for it.

## Tried and ruled out
Comparing whole lines (`.trail/` against `.trail/*`): the repo's own rules did not match, so `.trail/` was appended after its `!.trail/learnings/` exception and ignored the learnings again (#619, #598).
Asking `git check-ignore` in a scratch repo: tests may not run git, and a line-free check by rule name is enough.

## Watch out
A `/.trail/` line in info/exclude hides learnings even when `.gitignore` shares them: git does not descend into an ignored folder, and a `!` line cannot reach inside it.
exclude_paths drops that old line when it writes the new rules.
