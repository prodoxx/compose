---
title: "A wake is for an action only: quiet and silent stalls ride along, a wait on the owner raises none, and wakes are counted (#542)"
author: Reggie
date: 2026-12-19
scope: repo
status: active
src: agent
touches:
  - bin/fc_wake.py
  - bin/fc_watch.py
  - bin/fc_rewake.py
  - bin/fc_status.py
  - bin/fc_decide.py
  - tests/test_wakes.py
  - tests/test_stallwait.py
---

## Decided
- fc_wake holds what wakes a session (is_info, URGENT, ATTENTION, is_quiet moved out of fc_watch, which was at the 600-line cap). `stall=quiet` and `stall=silent`, `load=released` and the load tells are routine: they print in the next wake that needs action. A stall alone wakes after STALL_HOLD (2 hours) as a backstop, so a project that really stalls is not unseen for ever; the others keep INFO_HOLD.
- watch_stalls raises no quiet, silent, serial, undispatched or idle stall while only the owner's answer is open: an open waiting item that stops work, nothing pending, no live run, no teammate at work, and the lead's newest report is not a needs-user (waits_on_all still decides that one, 2026-11-30).
- A wake is counted in `~/.compose/compact/wakes.jsonl` (its own file: tests read the compaction log whole). The watch records `wake` on a rewake; the Stop hook (cmd_rewake) calls fc_wake.judge, which finds the newest non-assistant transcript record holding "compose watch woke you" and logs `wake-judged` with acted = the turn after it ran a tool that is not a look (Read, Grep, Glob, or a Bash command starting `compose status|waiting|decisions|fleet|cost|show|crew read|watch --now`). `compose status` prints one `wakes` line per session.
- `compose status --digest --all-repos` answers "where are we" for every repo of the active workspace on this machine (fc_repos.paths) in one run.
- `compose decide --ruling` prints the decision's words in the `ruled:` instruction and in the note to the team lead, not only `D<n>`.

## Tried and ruled out
- Never waking on quiet or silent at all: a lead that herdr shows working but is stuck would go unseen. The two-hour hold keeps a floor.
- Counting any tool call as acted on: a turn that only ran `compose status` and answered "nothing new" is the noise the count is for.

## Watch out
- A held stall line lives in the parked watch's memory. If the session starts a new turn the watch is killed and the line is lost (its key is already in `fired`); a stall that matters comes back as another kind (idle, closable, ended) or is seen in `compose status`.
- Not judged: a wake whose turn the session never finished, and a wake text that arrives in a transcript record this code cannot find (it needs the string "compose watch woke you" in a non-assistant record).
