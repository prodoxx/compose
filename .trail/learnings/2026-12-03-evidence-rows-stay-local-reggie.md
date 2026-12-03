---
title: Evidence rows stay local and are never posted as comments; only the Evidence table goes to Linear or the GitHub PRs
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
  - bin/fc_ghevidence.py
---

## Decided
- Every project keeps its evidence rows in results/evidence.jsonl (append only, one row per line with `issue` and `at`). No row is posted as a comment, on Linear or GitHub (the product owner: "stop posting the evidence runs in linear comments and github, keep it local").
  Why local is enough: every reader is compose itself (what counts, jev sufficiency, reroute), `resume` reads only local files (resume.json, task results, runs.json), and a row only counts while its run id matches results/runs.json, which was always local, so the Linear copy never made state survive a lost machine.
- The `## Evidence` table stays: on the Linear issue's description, or with `evidence: "github"` as one comment per PR (marked `<!-- compose:evidence -->`, rewritten in place). `evidence` is "linear" (default) or "github", the workspace's in ~/.compose/config.json, beaten by verify.json; a bad value exits naming the file, checked in the terminal before run, resume, verify or stack detach.
- With github, every full verify submits the stack as drafts (no layer checks; a moved draft is lease-pushed), writes the tables, and only a passing verify whose tables all landed marks the drafts ready. A moved layer whose PR is already ready still needs the product owner's --update go; a failing verify never un-readies a PR. It replaces submit_after_verify and makes push_stance "auto".
- Projects started before this read their old `Evidence:` comments from Linear into the file once per issue (fc_evidence.adopt, results/evidence-adopted.json), so in-flight tasks keep the rows that count.

## Tried and ruled out
- PR comments as the store: no home for rows before the stack is submitted, and re-cut layers scatter a task's rows.
- A process-global "current project" so ledger calls keep their signatures: hidden state; proj is passed first to add_row, record, rows, task_rows, refresh.

## Watch out
- Only a disk that cannot be written leaves a row unsaved now (UNSAVED, "verify FAIL  evidence not saved").
- fc_tasks cannot import fc_evidence (module rank), so the target lives in fc_config.evidence_target / project_evidence.
- `compose clean` deletes evidence.jsonl with the results; the tables on Linear stay.

In the code: bin/fc_evidence.py (store, adopt, rows, refresh), bin/fc_ledger.py (add_row), bin/fc_ghevidence.py (publish, ready), bin/fc_ship.py (layer_gate draft, evidence_to_github), bin/fc_config.py (evidence_target).
