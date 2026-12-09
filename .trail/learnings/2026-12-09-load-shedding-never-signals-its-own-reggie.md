---
title: "Load shedding never signals its own tree, and a load hold ends by the marks in the config now (#538, #531)"
author: Reggie
date: 2026-12-09
branch: fix-538-531-load
cost: { minutes: 8, tokens: 120191 }
id: l-26f34dbd
scope: repo
status: active
src: agent
touches:
  - bin/fc_config.py
  - bin/fc_load.py
  - bin/fc_run.py
  - bin/fc_status.py
  - docs/config.md
  - tests/test_load.py
  - tests/test_proc.py
  - tests/test_shed.py
---

## Decided
- A shed tick runs inside compose watch and rewake, which live in a teammate's session tree. It now skips any recorded tree that holds its own pid, for both pausing and freeing, so it can never SIGSTOP itself while holding shed.lock (that froze every tick on the machine until someone sent SIGCONT by hand).
- shed.lock holds the holder's pid. A tick that finds the lock taken and the holder stopped (ps stat T) sends it SIGCONT, so a holder stopped by anything else lets go.
- Paused sessions resume one every 10 s (RESUME_STEP) once the load is below low, not one a minute. Pausing stays one a minute.
- fc_load.limits() reads the load block through fc_config.load_marks(), from the config file on every call. A scratch config (code compose starts, compose timed) has no marks, so it reads the account's own ~/.compose/config.json: that is how the 24/16 vs 200/150 disagreement of #503 goes away at the source.
- A hold and a warning now end below the low in the config now, whoever began them (held_lim and warn_lim are gone from load.json; old files with them are fine). A hold made under marks since edited does not outlive them.
- SCOPED_RE takes hyphens in file names and a bare name filter on vitest or jest, so those runs take a quick lane and skip the load gate. compose timed also bounds its suite wait by its own limit (fc_load.wait(limit=...)): a hold that long exits 124 with the reason, the command never started.

## Tried and ruled out
- Keeping #503's "ends below the low of the process that began it": with every process reading the same config it no longer protects anything, and it is what kept a stale 24/16 hold alive under 64/48.
- Resuming every paused tree at once when the load falls: one every 10 s avoids a load spike when 11 sessions wake together.

## Watch out
- Two processes on different non-scratch COMPOSE_CONFIG load blocks on one HOME can flip the shared hold again (#503). Only tests and hand-made configs do that.
- A flag value on vitest/jest (`--reporter verbose`) reads as a name filter, so that run skips the load gate. Accepted: a mis-scoped full run costs a load spike, a mis-scoped filter run costs 30 minutes.
- Tests must stand in for os.kill and ps (see ShedPause); a test of the tick that sends a real SIGSTOP is refused.
