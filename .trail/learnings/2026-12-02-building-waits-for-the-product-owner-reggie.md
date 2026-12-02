---
title: "Building waits for the product owner's explicit go to build; planning never waits"
author: Reggie
date: 2026-12-02
branch: fix-explicit-build-go
cost: { minutes: 40, tokens: 694941 }
id: l-dc00ae45
scope: repo
status: active
src: agent
touches:
  - SKILL.md
  - sections/3b.md
  - sections/0h.md
  - bin/fc_decide.py
  - bin/fc_tasks.py
  - bin/compose.py
---

## Decided
- While the product owner is present, starting implementers (`compose run`, `compose resume`) needs their explicit go to build that feature, in their own words, or a standing go that covers it.
  The bug: an engineering manager answered "did I ever approve implementing?" with "not explicitly", having built on "looks good to me", "u can continue", and a command it had suggested.
  The lean defaults rule "nothing waits for an approval" (2026-11-02) is reversed for the build only; Intent, stories, plan, tasks and spec-check still never wait, and a wait still holds only the action it gates.
- The go is `compose decide --project <slug> --new "build go for <feature>: ..." --quote "<their words>"` (fc_decide.BUILD_GO). It lands as a D line on the map and in results/build-go.json, which the gate reads, so the gate needs no Linear read.
  It is refused without --quote, with --ruling, and as an away or yolo recommendation: only the product owner's words make one.
- The gate is fc_buildgo.require, called in compose.py main for run and resume before they detach, so a prompt slip cannot start a build and the refusal prints in the terminal, not in a detached log.
  Away, yolo, night (any posture file) and a project the factory dispatched (factory.json dispatched[*].project) need no go; the digest still lists what started.
- Asked "did I approve X", an agent answers from `compose decisions`, never from inference.

## Tried and ruled out
- Gating inside fc_run.cmd_run: a dozen tests call it directly with mocks, and the CLI entry is the one path a person or agent actually uses.
- Recognising the go by a regex on the design-approval line (APPROVAL): that is the very line the product owner's "looks good" already produces.

## Watch out
- A project the factory dispatched and later removed from factory.json (after verify) needs a go again for a re-run; the refusal line says how to record it.
- fc_watch stall nudges (undispatched, idle) do not know about the go; a nudge to dispatch is answered by the refusal line, which names the decide command.
