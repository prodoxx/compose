---
title: "A stack's chain, layers and project branch stand on one base, and a layer changed outside compose is followed or stops the rebuild"
author: Reggie
date: 2026-12-09
branch: fix-537-540-547-548-stack
cost: { minutes: 10, tokens: 128971 }
id: l-a91e0a2f
scope: repo
status: active
src: agent
touches:
  - bin/compose.py
  - bin/fc_adopt.py
  - bin/fc_drift.py
  - bin/fc_ship.py
  - bin/fc_stack.py
  - docs/cli.md
  - layer-heads.json
  - sections/4.md
  - tests/drift_kit.py
  - tests/modules/rank.txt
---

## Decided
- The chain, the layers and the project branch must stand on one base (#537, #540, #547, #548). `fc_drift` (new) holds the checks, `fc_adopt` the follow-the-layers move.
- #537: layers are cut on the ref the base moved to (`built`, origin/main when local main is behind), the chain rebases onto the project branch. A task branch rebuilt on `built` holds commits the project branch lacks, so the rebase copied them and the layer build conflicted. `register_stack` now asks `fc_drift.one_base` first: it moves a project branch that only trails `built` forward (reset --keep), and stops before changing a branch when the project branch has own commits. A build STOP puts the task branches back (`put_back`).
- #548: compose records the tip it built each layer at, and the head it pushed, in `<project>/layer-heads.json`. A layer whose tip is not the recorded one holds work the rebuild (`git branch -f`) would delete: `register_stack` and run start stop, naming the commits and the task branch to cherry-pick them onto. Commits the task branch holds already by patch-id (git log --cherry-pick) are accounted for. The small-fix rule in SKILL.md names a task branch now.
- #547: a layer head on GitHub that is not the recorded push, with commits the local layer has no copy of by patch-id and that the base lacks, is never rebuilt or pushed over (`pushed_over` before the build, `foreign_push` in the submit gate, which now judges every layer before the first push). `--overwrite` is the way past. `compose stack --adopt [origin]` makes the task branches, the project branch (and from origin the local layers) follow layers rebased by hand: each task commit is matched to its copy by author email and author date (subject only as a tie-break), all or nothing, old tips under refs/compose/adopted/.
- #540: `trunk_copy` moves the project branch forward only: the copy must carry more commits over what it shares with the trunk. A copy that is older (the trunk was set onto rebased layers, the task branches were left on the old base) stops `run` before it clones anything, pointing to `--adopt`.

## Tried and ruled out
- Committer date to tell which copy is newer: a scripted rebase in the same second ties, and compose's own cherry-picks keep the committer date.
- Keeping a commit made on a layer by cherry-picking it onto the rebuilt layer: the layers must add up to the chain's tree (`differing_files`), so a kept commit would fail that check; the task branch is where it belongs.
- Detecting a commit made on a layer without a record (no recorded tip): a redone task's old layer commits look the same, so a legacy layer is not protected until its next build writes the record.
- Tests run no git (tests/hermetic.py): the git calls of fc_drift and fc_adopt are tested on a commit graph (tests/drift_kit.py). The issue repros (bare origin, scratch HOME, stand-in gh) were run by hand against real git.

## Watch out
- `layer-heads.json` is written by `register_stack` after the layers build (also for verify's check_only) and by `compose land` (accept). Anything else that moves a layer branch must call `fc_drift.accept`, or the next stack stops on it as a hand edit.
- `git rebase --update-refs` also moves a task branch that shares a hash with a layer (layers cut from unchanged tasks are the same commits); a hand-rebase test needs task and layer hashes to differ.
- A task whose commits have no copy is "new" only above the highest task that has one; below it, adopt stops and names the commit.
- fc_stack.py and fc_layers.py are near the 600-line module limit; new helpers go in fc_drift.
