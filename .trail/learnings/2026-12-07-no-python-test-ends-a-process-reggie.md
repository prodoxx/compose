---
title: "No Python test ends a process either: a signal from a test process is refused, and a test that needs a live process takes one that ends by itself"
author: Reggie
date: 2026-12-07
branch: no-process-ending-tests
cost: { minutes: 1, tokens: 1681 }
id: l-18621785
scope: repo
status: active
src: agent
touches:
  - tests/hermetic.py
  - tests/run.py
  - tests/test_hermetic.py
  - README.md
---

## Decided
- The product owner ordered every test that ends processes on their machine removed, after a bp test with a wrong number ended their applications. This covers compose's Python suite too, not only bp's.
- Removed: every test in which the test, a helper or compose itself sent a real signal (40 tests in 11 files, found by running the suite with every os.kill and os.killpg call recorded, not by a text search).
- The shared setup refuses signals now: in tests/hermetic.py os.kill and os.killpg raise an AssertionError for any signal but 0, so a new test that reaches a real kill fails with a message instead of sending it. The one sender left is subprocess.run ending its own child after a timeout.
- A test of code that ends a process stands in for the call (mock.patch.object(os, "kill")) and checks what it was asked to send.
- A test that only needs the pid of something running takes hermetic.live_process(test): a child that reads its stdin and ends when the test closes it. About 35 tests (the night, update, factory status and niceness tests) were kept this way instead of being deleted, because their only signal was the cleanup of such a helper.
- tests/run.py no longer starts each test file in a session of its own and no longer kills them on Ctrl-C: they stay in the runner's process group, so the terminal's Ctrl-C or a stop of the group reaches them directly.

## Tried and ruled out
- Finding the tests by searching for "kill": it lists stand-ins that send nothing and misses fc_proc, fc_rewake, fc_jev and `compose factory stop` sending real signals from inside a test.
- Keeping hermetic.listen(), which wrote a pid to a file and SIGKILLed every pid in that file when the test ended: a number in a file is exactly what went wrong before.

## Watch out
- The refusal covers the test process only, because it replaces os.kill there. A child command a test starts (a `compose` subprocess, a shell script, node) is not covered by it, so a new test that starts one needs a look at what that child can signal.
- The real park code ends its sibling jobs with SIGTERM when one wakes, and which job is reaped first depends on timing: the Park tests stand in for os.kill so that a slow machine cannot turn that into a refused signal.
- The real-browser design-match tests are gone (they launched Chromium and ended it with pkill by pattern). Design match against a real page is checked by hand.

In the code: tests/hermetic.py `_no_signal`, `live_process`; tests/run.py; tests/test_hermetic.py `test_a_signal_from_a_test_is_refused_and_asking_whether_a_process_is_there_is_not`; README.md "Development".
