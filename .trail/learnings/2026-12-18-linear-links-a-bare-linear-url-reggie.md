---
title: "Linear links a bare linear.app URL with the issue id or document title (#603, #620)"
author: Reggie
date: 2026-12-18
branch: fix-603-620-linear-url-links
id: l-603620ab
scope: repo
status: active
src: agent
touches:
  - bin/fc_plan.py
  - bin/fc_linearlock.py
---

## Decided
Linear rewrites a bare `https://linear.app/.../issue/...` or `/document/...` URL into `[JOB-7](url)` or `[document title](url)`, a link whose text is not the URL.
`LINEAR_URL` in fc_plan only undid a link whose text equals its target, so `fc_linearlock.lost` saw words the sent line never had and called a write that landed lost.
`linear_markdown` now reads a `[text](https://linear.app/...)` as the URL, in one place, so `lost`, `same_markdown` and `same_words` all agree.
Only linear.app targets are undone: a link to another host with a title is a real change.

## Watch out
A text sent as `[a title](linear url)` and stored with another title now reads as the same text. The lost-write check compares words, so a retitled link is not a lost write.
`--append` ended the body inside `## Evidence` when that was the last section, and compose rewrites Evidence whole; fc_plan.append_text puts the text above it.
- #597: `update` printed `updated` after await_write only warned that Linear still served the old body for 30 s; sections/1.md reads that line as proof of the write. await_write now returns False in that case and `update` exits 1 (not confirmed). Making await_write itself raise was tried and ruled out: the delivery, decide, route, readiness and prd writers share it, and test_delivery's fake never serves what it is sent.
