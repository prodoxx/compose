---
title: "bp launch never reads the macOS Keychain, so no Chrome Safe Storage dialog"
author: Reggie
date: 2026-12-06
branch: main
cost: { minutes: 1, tokens: 2908 }
id: l-be353e5b
scope: repo
status: active
src: agent
touches:
  - bp/bin/bp.mjs
  - bp/test/bp.test.mjs
  - bp/fixtures/fake-chromium.mjs
  - tests/test_designmatch.py
---

## Decided
- Every Chromium that bp launch starts gets --use-mock-keychain and --password-store=basic (the flags Playwright passes to the same builds). Chrome then encrypts a profile's cookies with a fixed key and never goes to the Keychain. This is issue #541.
- Why it asked at all: Chrome keeps the key for a profile's cookies in the Keychain item "Chrome Safe Storage" (Chrome for Testing is a branded Chrome, so it shares the item with the user's own Chrome). macOS shows a dialog whenever it does not know the caller. There are two ways to get there, and one cause:
  - a launch under another HOME. macOS finds no login keychain there and asks to make one. Compose's own tests do this: tests/hermetic.py gives the process a temp HOME, and tests/test_designmatch.py starts a real Chrome for Testing through bp with that environment. So every run of that test file by any agent put a dialog on the screen for about two seconds. This is the one the product owner kept seeing.
  - a Playwright build macOS has not seen yet (a different code signature). That dialog also holds every http navigation until it is answered, so launch calls the build broken after 15 s.
- No opt-out flag: the product owner said it must never ask.
- The bp tests that start Chromium themselves (not through launch) pass the same two flags.
- The automated test checks the arguments with the fake browser (FAKE_ARGS). A test against the real Keychain was dropped: it would have to read Chrome's cookie encryption (v10, PBKDF2 of "mock_password") or the macOS unified log, and both break for reasons that are not this bug.

## Tried and ruled out
- Looking for the dialog with `pgrep SecurityAgent` right after a launch: on a build that is already allowed, with the real HOME, there is no dialog and nothing to see, yet Chrome still reads the real key. Only the cookie key or the authd log shows it.
- jev and Frame0 as the source: jev attaches to a browser bp started, and Frame0 is an Electron app with its own "Safe Storage" item. bp launch is the only place compose starts a Chrome.

## Watch out
- A profile first used before this change loses its cookies once (its sites ask for a login again), because Chrome cannot read what it encrypted with the Keychain key. It loads pages as usual.
- The code change is in commit 458264b67, whose title is about `compose fleet --json`: another session working in the same checkout committed everything in the working tree while this fix was not yet committed.

In the code:
- bp/bin/bp.mjs: NO_KEYCHAIN, spread into the launch arguments.
- How to see a Keychain request (the dialog) from a Chrome for Testing, with no dialog needed: `/usr/bin/log show --start "<time>" --info --predicate 'process == "authd" AND eventMessage CONTAINS "evaluates" AND eventMessage CONTAINS "Chrome"'`. A launch under a temp HOME shows the right `system.keychain.create.loginkc` and a `Successfully spawned SecurityAgent` line. In zsh write /usr/bin/log: `log` alone is a shell builtin.
- Repro before the fix: `python3 -m unittest tests.test_designmatch.Browser`, then that log query: one request. After the fix: none.
- Which key a profile used: let a page set a cookie, wait about 34 s for Chrome to write it (a SIGTERM does not flush it), then decrypt `encrypted_value` in `<profile>/Default/Cookies` (after the `v10` prefix) with AES-128-CBC, key PBKDF2-HMAC-SHA1("mock_password", "saltysalt", 1003 rounds, 16 bytes), IV 16 spaces. It decrypts only when the mock keychain was used.
