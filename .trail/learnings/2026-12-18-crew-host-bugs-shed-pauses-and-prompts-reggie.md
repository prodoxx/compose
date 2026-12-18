---
title: "Load shedding leaves turns and queued starts alone, crew prompt confirms its turn, and a Rex that does not answer is not a gone agent (#595, #610, #611, #612, #613, #627)"
author: Reggie
date: 2026-12-18
branch: worktree-agent-a7cb9034dc9261411
cost: { minutes: 90, tokens: 600000 }
scope: repo
status: active
src: agent
touches:
  - bin/fc_rex.py
  - bin/fc_lead.py
  - bin/fc_fleet.py
  - bin/fc_shed.py
  - bin/fc_stall.py
  - bin/fc_watch.py
---

## Decided
- Rex reports `error` for a turn that ended on an API error ("Resend your message to try again"). `fc_rex.STATUS` still maps it to `blocked` for readers, but `fc_rex.prompt` refuses on the raw state `blocked` only, so an error pane takes the message it asks for. `crew prompt --force` types over a `blocked` Rex pane that shows no dialog; herdr and the Herdr app refuse a blocked pane themselves, so `--force` does nothing there.
- `crew prompt` passes `confirm=True`: in Rex, when no turn (working or blocked) shows within PROMPT_START_WAIT after text and Enter, it presses Enter once more and then fails with `agent_prompt_stalled`. Only `crew prompt` asks for it: the first brief of `crew start` goes through `await_start`, which already retries, and a stall error there would close the tab.
- `rex_err` counts calls that failed or timed out (`fc_rex.MISSED`); `crew read` says the host did not answer when an agent was not found while that count grew. Before, a timed-out `rex ls` read as "no sessions" and the agent as gone.
- The shed leaves a tree that holds `compose crew start` alone (the waiting start is in its teammate's tree, so a SIGSTOP froze it past every open gate) and a teammate whose pane status is `working` (a stopped session cannot answer its API stream). The teammate's record now carries its pane (`fc_started.record(..., pane=)`); a record without one is paused as before. When every candidate is on a turn the host is asked again after PAUSE_STEP, not every tick.
- The watch counts quiet and silent from the end of a shed pause: `fc_shed.quiet_from` is now while a session of the project is paused, else the last resume (`shed.json` `resumed`). `fc_stall.observe` restarts an agent's status spell after 10 minutes with no look, so a status last seen 20 hours ago no longer dates a silence.

## Tried and ruled out
- Silencing `stall=quiet` while the team lead's pane reads `working`: the 4-minute quiet alarm for a working lead is a documented rule with tests, so cutting it is a product decision, not a bug fix. The false alarms for a lead 1 to 4 minutes into its start come from that rule.
- #625 (`crew start --repo` crash) did not reproduce: with an existing `--repo` the flow is the same as without it, since `project_dir` rewrites `a.repo` to the project's worktree. Only a `--repo` that is not a folder crashed (git ran in a missing cwd); that now exits with a message.

## Watch out
- `tests/test_supervision.py` rewake test used `clear=True` on the environment, which drops HOME: it read the real `~/.compose` shed state and woke on real load events. It now sets COMPOSE_NO_LOAD.
- A project whose teammates are mostly `working` is rarely paused by the shed now: the load then falls to implementers and test runs.
