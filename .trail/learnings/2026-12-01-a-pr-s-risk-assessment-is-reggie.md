---
title: "A PR's Risk Assessment is rewritten by every submit, alone, whoever owns the rest of the body"
author: Reggie
date: 2026-12-01
branch: worktree-agent-a631e3cca14638c28
cost: { minutes: 29, tokens: 330606 }
id: l-b03265ad
scope: repo
status: active
replaces: l-2f70ed
src: agent
touches:
  - bin/fc_prrisk.py
  - "bin/fc_stack.py#write_risk"
  - "bin/fc_stack.py#register_stack"
---

## Decided
- The report was a PR whose Risk Assessment stayed at the level of its first version after fixes landed. Cause: the level was only judged by a passing verify (fc_prrisk.assess), and a submit only rewrote a PR's text when write_pr_text found the body still equal to what compose wrote last (pr_text.json). One edit by a person or a reviewer on GitHub (even a note under Tickets) made the whole body theirs for good, so the level froze. Reproduced end to end with a real git repo, a fake gh and a fake model: fix commit, passing verify (kept level high), submit, PR still said Low.
- A second face of it: a fix committed without a verify between made the kept entry stale (its tree changed), so a body compose still owned lost its section and a body a person owned kept the old one.
- compose stack --submit now calls fc_prrisk.refresh before it writes anything: assess on every layer, not fresh, told the confirmed findings of the last verify. A layer whose own diff is the one judged costs no call.
- The entry is keyed by diff_key, the hash of the layer's own diff from the ref it was cut on, blob ids and hunk line numbers left out. The old key was the layer's tree and the tree below it, which a chain rebase or a land rebase changes without changing the layer's change, so every rebase would have reassessed and, before that, dropped the section.
- A body compose does not own gets only its Risk Assessment section set (fc_prrisk.with_risk, fc_stack.write_risk): the section is its heading and the lines right under it, replaced where it stands, added after What changed when missing, removed when the layer has no current assessment (a stale level misstates the PR). Text after a blank line, CRLF line endings and every other section stay. pr_text.json is not touched, so the person's text stays theirs.

## Ruled out
- Refreshing in land_layer: a land rebases the layer onto the merged base, which does not change its own diff, and the PR merges at once.
- Refreshing in a preview (compose stack without --submit): it must stay free of model calls and gh; it shows the kept level only while the diff is the one judged.
- Rewriting a person-edited body whole: the edit is theirs; only the section that is compose's by rule (a PR file that states a risk is refused) is rewritten.

## Watch out
- Layers a submit leaves out (held tasks) are not in the list assess gets, so their kept entries are dropped as in a verify; they are judged when they join.
- tests/test_modules.py caps each bin module at 600 lines: fc_stack is at 563.
