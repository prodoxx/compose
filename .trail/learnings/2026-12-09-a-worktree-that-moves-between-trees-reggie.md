---
title: "A worktree that moves between trees keeps its node_modules, and the tool caches in it are another tree's results"
author: Reggie
date: 2026-12-09
branch: fix-546-layer-cache
cost: { minutes: 3, tokens: 106933 }
id: l-f0139d25
scope: repo
status: active
src: agent
---

## Decided
fc_installs.clear_caches removes .vite, .vite-temp, .vitest, .vitest-cache and .cache inside every real (own or copied) node_modules whenever the layer gate stands its worktree on a tree (fc_layergate, both the layer and the base checkout) and fc_sidetrees.at does (verify side worktrees, fixers, e2e shards).
The install itself stays.

## Tried and ruled out
Clearing in ready_checkout: it runs on task clones and repeated calls in one tree too, which would throw away a warm cache for nothing.

## Watch out
A linked node_modules (symlink to the main checkout) is skipped: its caches are shared and not ours to delete.
Any new place that moves a worktree between trees to run checks must call clear_caches (or fc_sidetrees.at).
Vitest caches a module by its own text, and an import.meta.glob<T>( list is cached with the file list of whichever tree ran first (#546).
