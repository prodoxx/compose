---
title: bp launch on a profile that restores its tabs
author: Reggie
date: 2026-12-01
branch: fix-bp-508-509-516
cost: { minutes: 56, tokens: 519876 }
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
- Every CDP call has a default limit (BP_CDP_TIMEOUT, 30s) and an Input event 6s, and the error names the call, so a hung page fails the command.
- Commands that work in a tab activate it first (in target()), instead of a separate activate command: a step that has to be remembered gets forgotten, and a hidden tab stops requestAnimationFrame so an eval that awaits a frame hangs. close and cookies do not activate; record never goes through target().
- click sends mouseMoved with button none, and sends mouseReleased even when mousePressed timed out. A click that opens a tab is found by comparing page target ids before and after, and the clicked tab is activated again.
- snap, hosts and clicktext list roots (documents and shadow roots) from one DOM.getDocument with depth -1 and pierce, then run the old in-page code inside each root with Runtime.callFunctionOn on a DOM.resolveNode object. That keeps the open-root and same-origin behaviour as it was and adds closed roots.
- A cross-site or extension iframe is not in the pierced tree. Its target id equals the IFRAME element's frameId, so Target.attachToTarget on that id (flatten) gives a session to read it. This replaced the Target.setAutoAttach idea in the issue: no event handling, and the targets come from Target.getTargets.
- clicktext presses the match at its DOM.getBoxModel centre with the same mouse sequence as click, so the click is trusted (isTrusted true) and reaches an iframe laid over the button.

## Tried and ruled out
- Starting bp profiles with session restore off. Chrome has no command-line flag for it, and the only way is rewriting the profile's Preferences, which bp should not do to a profile whose logins and extension state the caller keeps.
- Reproducing the Glassdoor mousePressed that never answers: a local page with window.open in onclick answered in under a second, so what makes the real call hang is still unknown. The fix bounds it and releases the button; it does not explain it.
- DOM.getBoxModel in a same-process iframe (even a data: one) is already in the tab's viewport, but getBoundingClientRect in it is iframe-local. snap and hosts add the iframe element's corner for the second, and a click adds nothing for the first. Mixing them up puts the click in the wrong place.

## Watch out
- On Chrome 156 (the only Playwright build here) a plain bp kill (SIGTERM) then launch did not restore tabs, so #508 does not show up by itself. The repro that does: a BP_CHROME wrapper script that adds --restore-last-session, with BP_HEADLESS=1 and --ext (headless=new loads extensions). The issue's own run was on Chrome 149.
- In headless=new the same thing happens as in a window: after window.open the clicked tab reports visibilityState hidden and a requestAnimationFrame eval never returns, so the repro does not need a visible browser.
- Verified with a real extension iframe (chrome-extension://.../allow.html, web accessible) inside a closed shadow root: clicktext lands a trusted click. An MV3 extension page cannot use inline onclick handlers (CSP), so a test page for it needs a script file.
- Cross-site only splits into its own process on site isolation: localhost versus 127.0.0.1 are different sites, same host with another port is not.
