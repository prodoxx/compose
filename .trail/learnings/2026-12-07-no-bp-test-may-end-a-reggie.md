---
title: "No bp test may end a process: not the test, not a stand-in, not bp while under test"
author: Reggie
date: 2026-12-07
branch: main
cost: { minutes: 17, tokens: 135514 }
id: l-16779cd7
scope: repo
status: active
src: agent
touches:
  - bp/README.md
  - bp/fixtures/fake-ssh.mjs
  - bp/fixtures/sealed.mjs
  - bp/test/bp.test.mjs
  - bp/test/remote.test.mjs
---

## Decided

- The product owner's rule, after a bp test killed every app they had open: remove any test that does live killing on their machine, and do not write a test for everything.
- So bp's tests start nothing that outlives its own command and send no signal. Not tested any more, checked by hand on the real machines instead: `bp kill`, any `bp launch` (real, fake, local or on the fake host), tab commands against a browser, time limits and approvals that make bp end its own ssh, reconnects.
- This replaces the earlier note in this repo that said the remaining tests still let bp's stop scripts end fake browsers. They do not.
- The sandbox stays as a second lock: `npm test` in `bp/` runs sealed, and `node --test` run directly refuses.

## Watch out

- Before adding a bp test, ask: does anything in it have to be stopped? If yes, it is a hand check, not a test.
- A hand check on the working Mac: every `bp launch` carries `--headless` or an explicit `BP_HOST=<the browser host>`.

In the code: the first lines of `bp/test/bp.test.mjs` and `bp/test/remote.test.mjs`, `bp/fixtures/sealed.mjs`, the Tests section of `bp/README.md`.
