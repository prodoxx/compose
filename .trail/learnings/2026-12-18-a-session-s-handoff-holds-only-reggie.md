---
title: "A session's handoff holds only what no file holds, under 600 words"
author: Reggie
date: 2026-12-18
branch: main
cost: { minutes: 109, tokens: 797952 }
id: l-d2cd33db
scope: repo
status: active
src: agent
touches:
  - sections/0t.md
  - bin/fc_config.py
  - bin/fc_models.py
  - docs/config.md
  - tests/test_config.py
  - bin/fc_layergate.py
  - bin/fc_reviews.py
  - tests/test_reviews.py
  - docs/cli.md
  - bin/fc_ghevidence.py
---

## Decided
The handoff a manager or team lead writes before a compaction, and before a team lead reports done, holds only what Linear, the board, results/ and the recorded decisions do not: the product owner's words not yet recorded, what each teammate waits on, and the next step. One line per item, no history, under 600 words.

## Tried and ruled out
A 3,000-word cap with no rule on what to leave out: sessions restated the whole project and wrote about 2,000 words each compaction, read back again after it.

## Watch out
The leave-out rule must be in the prompt compose types (fc_compactor), not only in sections/0h.md: the session never rereads the skill text at that moment.

In the code: bin/fc_compactor.py HANDOFF_WORDS and _HANDOFF; SKILL.md team lead handoff line; sections/0h.md.
