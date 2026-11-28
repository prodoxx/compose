---
title: "Risk reads the layer's own cut base, and a stripped checkout prefix stays a prefix"
author: Reggie
date: 2026-11-28
branch: worktree-agent-a980e809aead6e875
cost: { minutes: 29, tokens: 162495 }
id: l-1e006276
scope: repo
status: active
src: agent
touches:
  - bin/fc_prrisk.py
  - bin/fc_layers.py#build_layers
  - bin/fc_layergate.py#layer_pass
  - bin/fc_stack.py#reviewer_command
  - tests/hermetic.py
---

## Decided
- A layer carries `base`, the ref it was cut on (build_layers: `base` for the lowest, the tip below for the rest), and fc_prrisk.assess diffs `<base>...<branch>`. The review base the gate used to pass is not that ref: a local `testing` behind `origin/testing` has the layers cut on `origin/testing` (register_stack `built`), and a diff from the stale local branch read every commit the upstream gained as the layer's, so the Risk Assessment named a deploy script the layer never touched (#498).
- reviewer_command turns a checkout path that a command strips as a prefix (`${PWD#<root>/}`) into `$(git rev-parse --show-toplevel)`, which a reviewer's own checkout answers. The relative-path rewrite turned it into `${PWD#}`, which strips nothing, so a `docker exec -w /var/www/html/${PWD#...}` rerun command was wrong when copied.

## Tried and ruled out
- Printing the `${PWD#<root>/}` expression untouched (what the issue asked): the prefix is this machine's checkout path, so a reviewer would copy a path that does not exist on their machine, which #142 keeps out of a PR.
- Passing the built ref to the gate as a new argument: the layers already know what they were cut on, and gate's callers and tests stay as they are.

## Watch out
- tests cannot run real git (tests/hermetic.py refuses it), so the stale-base case is pinned with the diff keys of a mocked git; the end-to-end repro was a throwaway repo with origin ahead of a local review base.
