---
title: "A team lead past compact.restart is restarted, not compacted (#634)"
author: Reggie
date: 2026-12-19
branch: worktree-agent-a0f4865b656dd1d29
cost: { minutes: 28, tokens: 232672 }
id: l-32bf3055
scope: repo
status: active
src: agent
touches:
  - bp/README.md
  - bp/bin/bp.mjs
  - bp/test/bp.test.mjs
  - bin/fc_crew.py
  - bin/fc_lead.py
  - bin/fc_reports.py
  - tests/test_crew.py
  - bin/fc_ground.py
  - tests/test_ground.py
  - bin/fc_crewbrief.py
---

## Decided
- The Stop hook upgrades a lead's judged or ceiling compaction to a restart when its context is at or past compact.restart (120000, 0 = off). The compactor runs unchanged (idle window, handoff prompt, settle), then runs `compose crew restart --context` as a subprocess; fc_compactor ranks below fc_crew and fc_lead, so it cannot import them.
- --context ignores work in flight (last report not done, teammates live, run going), because that state lives in files and the host. It still refuses mid-turn and when handoff_gap says the handoff predates the story, and --force does not override those. A refusal falls back to /compact; a pane gone with no fresh lead ends the run as restart-failed.
- The restart is run from the lead's own env (COMPOSE_ROLE=orchestrator), so crew start would record reports_to=orchestrator and started_by=the lead's pane: fc_lead passes the old record's reports_to and started_by through the start Namespace.
- The lead got CLAUDE_CODE_AUTO_COMPACT_WINDOW as a backstop (200000, or ceiling+50000), because a long turn has no Stop and the lead reached 260k.

## Watch out
- Not exercised against a live herdr: the tests mock the subprocess and the host.
