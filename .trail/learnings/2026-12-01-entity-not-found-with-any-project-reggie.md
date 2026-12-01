---
title: "Entity not found with --any-project is Linear's answer, not the flag's (#522)"
author: Reggie
date: 2026-12-01
branch: fix-522-any-project
cost: { minutes: 27, tokens: 402516 }
id: l-5399f0b0
scope: repo
status: active
src: agent
touches:
  - bin/fc_implement.py
  - bin/fc_layers.py
  - bin/fc_prove.py
  - bin/fc_ship.py
  - bin/fc_sidetrees.py
  - bin/fc_stack.py
  - bin/fc_stackhold.py
  - bin/fc_status.py
  - bin/fc_verify.py
  - bin/fc_worktree.py
---

## Decided
The cause of #522 was not found, so no behaviour was changed, only the error text.
`compose linear` now prints Linear's `Entity not found` with the call it answers (the read of an issue, or the write after a good read), the id as sent and its form (identifier or UUID), and the workspace whose key asked.
With `--any-project` the line also says the flag only skips compose's project check.
The text is built in fc_linearapi.explain from fc_linearapi.CALLS, the last eight calls this process sent, and cmd_linear prints it.

## Tried and ruled out
- Argparse placement: the flag before the id, between, last, and before the action all parse to the same namespace (SubParser takes positionals anywhere), and send the same calls.
- Fake Linear over HTTP (LINEAR_URL) comparing the requests of `comment` and `update` with and without the flag: identical issue read (`issue(id: "JOB-857")`, the identifier as typed) and identical write (the UUID the read answered), except the `projects(filter: slugId)` lookup that only runs without the flag.
- A cached identifier -> UUID map: none exists for `comment` or `update`; the `get` cache is not read by them.
- Real Linear, read only: the four issues read fine with the flag and none was archived or trashed; an unknown id gives exactly `Entity not found: Issue` from the read.
- Linear says this for an id its key cannot see, so the likeliest causes are the wrong workspace (the active workspace is global in config.json: `compose workspace` switched by another session changes every later call) or a transient answer; neither was shown.

## Watch out
- fc_linear.py and fc_linear_cmd.py are at the 600 line limit: new Linear helpers go in fc_linearapi.
- Tests that replace fc_linear.linear_gql never record CALLS; drive the real transport through fc_linearapi._linear_post (see AnyProjectNotFound in tests/test_linear_cli.py).
