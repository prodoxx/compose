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
  - bin/fc_buildgos.py
  - bin/fc_buildgo.py
  - bin/compose.py
---

## Decided
- While the product owner is present, starting implementers (`compose run`, `compose resume`) needs their explicit go to build that feature, in their own words, or a standing go that covers it.
  The bug: an engineering manager answered "did I ever approve implementing?" with "not explicitly", having built on "looks good to me", "u can continue", and a command it had suggested.
  The lean defaults rule "nothing waits for an approval" (2026-11-02) is reversed for the build only; Intent, stories, plan, tasks and spec-check still never wait, and a wait still holds only the action it gates.
- The go is `compose decide --project <slug> --issue <id> --new "build go for <id>: ..." --quote "<their words>"` (fc_decide.BUILD_GO). It lands as a D line on the issue's map and in results/build-go.json, which the gate reads, so the gate needs no Linear read.
  It is refused without --quote, with --ruling, and as an away or yolo recommendation: only the product owner's words make one.
- The go is scoped to a Linear issue, not the project (the product owner's correction the same day: "the go should be whatever it is we are working on, a story or a feature").
  results/build-go.json is {issue id: {decision, quote, at}} (fc_buildgos); the first single-dict shape reads as a go on the project's feature.
  A go on a feature (or epic) covers every story and task under it, a go on a story covers that story and its tasks only, and an answer about one story never covers another.
  The line must name the issue it is recorded on (`build go for NEB-12: ...` on NEB-12), so the issue a go applies to is never a guess.
- The gate walks each task it would start (runnable, `--only`, not finished; for resume the halted run's remaining) up its parents in tasks.json (`issues[id].parentId`, story then feature, the project's feature always last) to the first issue with a go; the uncovered ones are grouped by story and named in the refusal with title, task ids and the exact decide command, plus the feature-level command.
  It refreshes the tasks from Linear first when a key is set, so a story added since the last sync is checked too.
- A go waits for the tech doc: `compose decide` refuses a go while the issue, an issue above it, or an issue under it links a `## Tech doc` with no live `the tech doc on <id> is approved` line (the readiness rule), unless the same command approves the issue's own tech doc.
  The reason: the agent built a feature without the product owner's approval of the tech docs.
  Another issue's tech doc needs its own decide on it; the refusal prints the command.
- The gate is fc_buildgo.require, called in compose.py main for run and resume before they detach, so a prompt slip cannot start a build and the refusal prints in the terminal, not in a detached log.
  Away, yolo, night (any posture file) and a project the factory dispatched (factory.json dispatched[*].project) need no go; the digest still lists what started.
- Asked "did I approve X", an agent answers from `compose decisions`, never from inference.

## Tried and ruled out
- One go per project (the first version): it let a go about one story build every story, and the question was never about which issue.
- Reading the tech doc approval only from the issue the go is recorded on: the feature's stories carry their own tech docs, and a feature go builds them.
- Gating inside fc_run.cmd_run: a dozen tests call it directly with mocks, and the CLI entry is the one path a person or agent actually uses.
- Recognising the go by a regex on the design-approval line (APPROVAL): that is the very line the product owner's "looks good" already produces.

## Watch out
- A project the factory dispatched and later removed from factory.json (after verify) needs a go again for a re-run; the refusal line says how to record it.
- fc_watch stall nudges (undispatched, idle) do not know about the go; a nudge to dispatch is answered by the refusal line, which names the decide command.
