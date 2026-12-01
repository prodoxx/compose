---
title: Why jev waits for late-drawn pages before BLOCKED can end a run
author: Reggie
date: 2026-12-01
branch: fix-511-jev-empty-page
cost: { minutes: 10, tokens: 154033 }
id: l-56ccc3c2
scope: repo
status: active
src: agent
touches:
  - jev/jev_ultrafast/agent.py
  - jev/jev_ultrafast/browser.py
---

## Decided
An app can draw its content after document.readyState is complete, so the first look sees an empty page and the model can only pick Wait, DONE or BLOCKED. BLOCKED is final, so it ended runs on pages that were about to render.
So the first look waits up to 10 s (CONTENT_WAIT) for text or a control, polling every 0.1 s, and reads a page that already has content once. The screenshot is taken once after the wait, so the fast path does the same work as before.
BLOCKED on an empty page is not final: act looks again for up to 5 s (EMPTY_WAIT) with no extra model calls, and if the page drew something, StalePage sends the model back to choose.
BLOCKED right after an action that changed the page gets one 250 ms second look, and the model chooses again if the page differs.
The BLOCKED stop reason always says how many controls and characters of text the page had. The counts are taken before an unnamed password field is dropped, so a password-only page is not called empty.

## Tried and ruled out
Skipping the model call on an empty page: the first-look wait already covers a fresh load, and the guard on BLOCKED also covers a page that empties after an action such as a route change.

## Watch out
A page that stays blank costs the 10 s first wait plus 5 s on BLOCKED before the run ends.
bp goal itself has about 16 s of startup and teardown even for a page with content; that is not the wait.
Wait chosen many times after a Log in click and then BLOCKED is a different shape and is not handled by this.
