---
title: "figma match reads closed shadow roots through bp eval --closed (#539)"
author: Reggie
date: 2026-12-09
branch: fix-539-closed-shadow
cost: { minutes: 4, tokens: 110175 }
id: l-3ba52dad
scope: repo
status: active
src: agent
---

## Decided
- MEASURE_JS runs inside the page, where a closed shadow root is unreachable (el.shadowRoot is null).
  So `bp eval <page> <js> --closed` first reads the tab with the piercing DOM.getDocument (bp's pageRoots, which lists closed roots), resolves each shadow root and stores host -> root in `globalThis.__bpClosed` (a WeakMap).
  MEASURE_JS walks `el.shadowRoot || __bpClosed.get(el)`.
  The measuring stays in one JS function, so visibility and style filtering is identical for open, closed and light DOM.
- Without the flag (or with an older bp that ignores it) nothing changes: open roots still work.
## Tried and ruled out
- Walking text nodes from a Python-side CDP DOM.getDocument: it gives no computed style or layout, so the visibility filtering and every measured property would have to be redone.
- A bp node test: bp's tests never start a browser (a test cannot end one), so the closed-root read was checked by hand on a real headless Chromium (open and closed root fixture) and the Python test pins the call and the JS lookup.
## Watch out
- bp parses `--closed` as a flag that takes the next word as its value when that word does not start with `--`, so keep it last in the argument list.
- Only roots of the tab's own session are exposed: a closed root inside a cross-site iframe is not reached (MEASURE_JS does not walk iframes anyway).
