---
title: "A team lead that only waits on the owner is not woken by stall alerts (#530)"
author: Reggie
date: 2026-12-09
branch: fix-530-stall-wait
cost: { minutes: 6, tokens: 113958 }
id: l-0f844444
scope: repo
status: active
src: agent
---

## Decided
- The loop was three causes: `quiet` held only for a needs-user with `parallel: none because`, `silent` skipped only done and needs-user, and compose's own rewrite of results/waiting.json counted as a sign of life (fc_watch.watch_snapshot), which gave `quiet` a new key 4 minutes after every report.
- waiting.json is no activity (like manager.json and watch*). A blocked report holds `quiet` through fc_stall.waits only while its waiting item (key `report:<name>:<at>`, fc_waiting.holds) is open and nothing moved since the report; a teammate's report, a task change or a newer report arms it again.
- `silent` skips a teammate whose newest report is a blocked with an open item. A blocked report from a teammate that opens no item (it does not report to the owner) still alerts.
- A needs-user holds when its parallel clause says `none because` or `can start now nothing` (fc_crew.PARALLEL_IDLE); one that names work to start keeps alerting.

## Tried and ruled out
- Holding on any open waiting item: a needs-user that waits on one answer while other work can start would go quiet, which 2026-11-30-a-wait-on-the-product-owner forbids.

## Watch out
- tests/test_stallwait.py drives the real watch_snapshot, watch_stalls, watch_filter and fc_waiting.sync on a virtual clock; copy it for the next stall loop.
- Not verified: why herdr showed the waiting lead as `working` for hours (the `silent` alerts depend on it).
