---
title: Evidence can go to GitHub PRs instead of Linear; the local file is the record and the PRs stay drafts until a verify passes
author: Reggie
date: 2026-12-03
branch: main
cost: { minutes: 1, tokens: 1418 }
id: l-63300538
scope: repo
status: active
src: agent
touches:
  - bin/fc_config.py
  - bin/fc_evidence.py
  - bin/fc_ledger.py
  - bin/fc_ship.py
---

## Decided
- `evidence` is "linear" (default) or "github": the workspace's in ~/.compose/config.json (top level or under workspaces.<name>), beaten by the project's verify.json `evidence`. Any other value exits naming the file; the project value is checked in the terminal before run, resume, verify or stack detach.
- On GitHub the ledger's record is a local append-only file, results/evidence.jsonl (one row per line with its `issue` and `at`), not PR comments read back. Why: rows are written long before any PR exists (run's red/attempt/final), layers are re-cut so a task can move between PRs, and run ids (runs.json) are already local, so "what counts" never depended on another machine. Readers (counted, sufficiency, reroute) read the file; a write never waits on the network, so nothing is ever "unsaved" in this mode.
- The PRs are a published copy: a task's rows on the PR of its layer (layers.json + results/prs.json), the feature's on the top layer's PR. Each batch is one comment with the same fenced `evidence` block, folded in <details>; each PR has one table comment starting with `<!-- compose:evidence -->`, rewritten in place. A row already in a PR's comments is never posted again, so no "published" file is needed.
- Every full verify (passed or failed) submits the stack as drafts (layer_gate with a.draft: no layer checks, a moved draft is lease-pushed), then publishes; only a passing verify whose rows all landed marks the drafts ready. A moved layer whose PR is already ready still stops for the product owner's --update go. github mode replaces submit_after_verify and makes push_stance "auto".
- Only the ledger moves. Task result notes, retrospectives and other Linear comments stay on Linear.

## Tried and ruled out
- Reading the ledger back from PR comments (store on GitHub): no home for rows before the stack is submitted, and re-cut layers would scatter a task's rows.
- A process-global "current project" so ledger calls keep their old signatures: hidden state; proj is passed explicitly (add_row, record, rows, task_rows, refresh, landed all take proj first).

## Watch out
- A ready PR is never put back to draft by a failing verify (a reviewer may be on it).
- fc_tasks cannot import fc_evidence (module rank), so the target lives in fc_config.evidence_target / project_evidence.

In the code: bin/fc_config.py (EVIDENCE, evidence_target), bin/fc_evidence.py (store, rows), bin/fc_ledger.py (add_row), bin/fc_ghevidence.py (publish, ready), bin/fc_ship.py (layer_gate draft, evidence_to_github, cmd_verify), tests/test_ghevidence.py.
