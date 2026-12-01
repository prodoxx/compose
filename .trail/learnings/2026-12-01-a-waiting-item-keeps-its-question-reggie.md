---
title: A waiting item keeps its question whole; the footer still cuts a few recommendations
author: Reggie
date: 2026-12-01
branch: fix-506-waiting-full-question
cost: { minutes: 6, tokens: 131902 }
id: l-39d9c2bd
scope: repo
status: active
src: agent
touches:
  - bin/fc_waiting.py
  - docs/cli.md
  - tests/test_waiting.py
---

## Decided
- `fc_waiting.LINE_MAX` is now 1000 and only guards against a runaway text. A needs-user is at most 300 characters (links not counted), so the item's `line` holds the question as written and every reader (`compose waiting`, `--all`, `--footer`, `compose ack`, the yolo digest) prints it whole (#506). The item had been cut at 120, which dropped the question and recommendation that come last, and the footer is handed to the product owner unchanged.
- The footer is one line per item, id and project first, never wrapped and never cut: the hook tells the session to end its message with those lines unchanged, and a hand-wrapped continuation line is the first thing a session reflows or drops. At most three items show, so three needs-user lines are about 900 characters.
- An open item an older version cut (a field of exactly 120 characters ending in `...`) gets its words back on the next sync from the report's status line, when the status line starts with the cut text (`fc_waiting._heal`). Without it the product owner's live WAIT items would stay cut until the teammate reported again.

## Tried and ruled out
- Cutting the footer at the end of the question sentence, or in the middle: the ask is the last sentence, and a cut that keeps it still loses what it is about.
- Keeping the full text in a second field next to the cut `line`: every reader would have to know which to print, and old items would carry only one.

## Watch out
- Left as it was, on purpose: the footer still drops the recommendation of an `answer` item (asked open, 0b) and cuts the recommendation of a report's `attend` item at 60 characters. A needs-user that spells `Recommendation:` loses what follows in the footer, though `compose waiting --all` shows it. A message that says "Recommend ..." without the colon is not split, so the footer shows it.
- `compose status` still prints `line[:100]` of each item that stops work (bin/fc_status.py); it is a summary line, not the ask.
