---
title: "A stack remembers the layers it built, so a submit costs the layers that changed (#584)"
author: Reggie
date: 2026-12-19
branch: worktree-agent-a94f5fcadd31d3b55
cost: { minutes: 30, tokens: 107163 }
id: l-108ccba3
scope: repo
status: active
src: agent
touches:
  - bp/README.md
  - bp/bin/bp.mjs
  - bp/test/bp.test.mjs
  - bin/fc_crew.py
  - bin/fc_lead.py
  - bin/fc_reports.py
  - tests/test_crew.py
  - bin/fc_ground.py
  - tests/test_ground.py
  - bin/fc_crewbrief.py
---

## Decided
- #584: build_layers keys each layer by (the tip below it, its commits, rewords.json, the commit convention, a digest of the code that builds a layer) in <project>/layer-cache.json. The same key is the same commits hash for hash, because cherry_pick_same keeps each commit's author and committer. A hit skips every pick of the layer and replays the notes it told the log.
- fc_layercache.prime reads author, committer, message and numstat of every commit in one git log, so commit_key, layer_message, commit_facts and cherry_pick_same ask git nothing. segments cuts the chain's commits per branch from one rev-list when they are one line of single-parent commits (else per-branch rev-list as before).
- _linearize reads each branch's tip from one for-each-ref and each reflog (one log -g for the whole chain) only when a branch is rebased, so an unchanged branch costs one merge-base. on_newer_base asks nothing when built is in the trunk.
- Measured on a real-git 80-task chain (10 layers): a resubmit with nothing changed 2258 git calls / 16.7 s to 237 / 2.0 s; a fix at task 75 2321 / 16.2 s to 396 / 2.7 s; a fix at task 5 3091 / 22.1 s to 1175 / 9.9 s. Layer and chain tips and trees were byte-identical to the old code's in every run (committer date pinned).

## Tried and ruled out
- Reusing a layer above a fix: a layer stands on the one below, so its commits get new hashes whenever the layer below changes. The cost that remains for a fix at task 5 is the 75 task branches rebased one by one (about 10 git calls each) and the 160 cherry-picks of the layers above.
- A fast path in _linearize that rebases onto the previous branch's old tip without the reflog search: the old tip is the deepest candidate nearly always, but a reflog tip of a lower layer can be deeper, and the search is what handles that.
- git rebase --update-refs for the whole run of branches above a fix: skips branches checked out in another worktree, and sets the committer date to now.

## Watch out
- The key includes a digest of fc_layers, fc_layergroup, fc_layerapply, fc_layercache and fc_message, so any compose update that changes them rebuilds every layer once. A change to what a layer is built from outside those files and the key needs CACHE_VERSION bumped.
- fc_layers.py is at its line limit; group_units and group_by_record moved to fc_layergroup (fc_layers keeps the names).
