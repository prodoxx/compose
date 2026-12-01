---
title: bp launch on a profile that restores its tabs
author: Reggie
date: 2026-12-01
branch: fix-bp-508-509-516
cost: { minutes: 21, tokens: 173292 }
id: l-45c323b9
scope: repo
status: active
src: agent
touches:
  - bp/bin/bp.mjs
---

## Decided
- launch proves a build by capturing the tab for its own URL, and retries a capture error until BP_SHOT_TIMEOUT runs out. Only a capture that never answers (noShots, the #467 case) or one still failing when the wait ends counts as a broken build.
- With no tab matching the URL (a redirect), after a moment any page that captures is accepted.

## Tried and ruled out
- Starting bp profiles with session restore off. Chrome has no command-line flag for it, and the only way is rewriting the profile's Preferences, which bp should not do to a profile whose logins and extension state the caller keeps.

## Watch out
- On Chrome 156 (the only Playwright build here) a plain bp kill (SIGTERM) then launch did not restore tabs, so #508 does not show up by itself. The repro that does: a BP_CHROME wrapper script that adds --restore-last-session, with BP_HEADLESS=1 and --ext (headless=new loads extensions). The issue's own run was on Chrome 149.
