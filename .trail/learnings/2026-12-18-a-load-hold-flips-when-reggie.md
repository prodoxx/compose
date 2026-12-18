---
title: "A load hold flips held/released when two processes read different marks (#628, #629)"
author: Reggie
date: 2026-12-18
scope: repo
status: active
src: agent
touches:
  - bin/fc_config.py
  - bin/fc_load.py
  - tests/test_load.py
---

## Decided
- Cause of `event load=held` and `event load=released` in one second at one average: a process whose COMPOSE_CONFIG is not a scratch one and has no `load` block (or is unreadable) judged the shared hold by the cores defaults (24/16 on 16 cores), while the account's config said 200/150. One held, the other released, every call. fc_config.load_marks() now falls to `~/.compose/config.json` when the config in use has no usable `load` block.
- The #629 line (held high 24, released low 150) was the same two processes, each line printing its own marks. A config of `{"low": 150}` alone was a real second way in: apply_config and load_marks only compared low and high when both were set, so high defaulted to 24 under a low of 150. Both now compare with the defaults filled in (fc_config.load_defaults); apply_config refuses it naming both values, load_marks drops the block.

## Tried and ruled out
- A separate suppression of held/released pairs that change nothing: with one valid low-below-high pair per machine a same-average pair cannot happen, so none was added.

## Watch out
- Two processes that each have their own non-empty `load` block still judge by different marks; that is a config choice.
