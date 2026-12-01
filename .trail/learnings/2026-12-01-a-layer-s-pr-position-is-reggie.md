---
title: "A layer's PR position is its place in the stack now, its branch number is only its name"
author: Reggie
date: 2026-12-01
branch: fix-514-510-stack
cost: { minutes: 11, tokens: 165796 }
id: l-fde4f332
scope: repo
status: active
src: agent
touches:
  - bin/fc_stack.py
  - tests/test_layer_text.py
  - docs/cli.md
---

## Decided
- A layer branch number is an identity: `build_layers` keeps a recorded name and numbers a new layer above the landed ones, so once layer-01 merged the stack is layer-02 and layer-03. The title's `(i/n)` was `int(branch suffix)` over `len(layers)`, which read `(2/2)` and `(3/2)` (#510, reproduced on a real repo with layer-01 landed on origin/main and a `gh` shim that reports it MERGED).
- `layer_pr(repo, proj, l, metas, layers)` now takes the place and the count from `layers` alone (the index of `l` in the stack as it stands, and its length), so the two cannot disagree; the preview and the submit path both go through it. Branch names, `layers.json` and the PR text file names (`pr_names`, from the tasks) are untouched.

## Watch out
- Any new number shown to a person (a title, a comment, a plan line) should count from the list of current layers, never parse the branch name.
