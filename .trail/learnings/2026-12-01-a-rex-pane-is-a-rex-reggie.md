---
title: A Rex pane is a Rex pane on REX_BLOCK alone
author: Reggie
date: 2026-12-01
branch: fix-519-rex-block-host
cost: { minutes: 3, tokens: 112876 }
id: l-4c5e6f49
scope: repo
status: active
src: agent
---

## Decided
- fc_host.kind() takes REX_BLOCK plus a rex binary as a Rex pane, as fc_core.session_id already read REX_BLOCK alone. Some panes (the engineering manager's, #519) carry REX_BLOCK without REX_SESSION, and the old both-variables rule made `crew start` refuse with "no terminal host" inside Rex.
- Nothing needs REX_SESSION: the only reader was fc_rex.space, which uses it to put a new project session under the session this one runs in. fc_rex.my_session() now takes REX_SESSION when set, else asks `rex block inspect <REX_BLOCK>` (it answers `session_id` and reaches any block, since cli_env drops REX_SESSION and REX_BLOCK from every rex call), else None and the project's session gets its plain name.
- fc_fleet.attach (bare compose) counts REX_BLOCK as inside a host too, so a pane with only the block is not offered a second host.

## Tried and ruled out
- Failing with a message that names the missing REX_SESSION: nothing downstream breaks without it, so refusing would only move the old bug.
- `rex whoami` for the session: it answers the server's identity and the caller's uid, not the pane's session or block.

## Watch out
- Why such panes lack REX_SESSION is still not known; the fix does not depend on it.
