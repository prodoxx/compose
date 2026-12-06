---
title: "Jev runs through OpenRouter on the workspace's OpenRouter key, with no TypeSafe key"
author: Reggie
date: 2026-12-06
branch: main
cost: { minutes: 38, tokens: 296400 }
id: l-4ba8debe
scope: repo
status: active
src: agent
touches:
  - bin/fc_rex.py
  - docs/hosts.md
  - tests/test_rex.py
  - bin/compose.py
  - bin/fc_fleetview.py
  - bin/fc_host.py
  - docs/cli.md
  - tests/test_background.py
  - tests/test_host.py
  - bin/fc_models.py
---

## Decided
- Jev (TypeSafe's decision model) is called through OpenRouter's System One endpoint, which takes TypeSafe's exact request and answer shapes. One fewer account and key: Jev bills to the active workspace's OpenRouter key, like everything else.
- The model id stays `jev-latest`; OpenRouter routes it to `~typesafe/jev-latest`. `JEV_MODEL` (env or ~/.compose/.env) pins another, e.g. `typesafe/jev-1.14`. Keeping `jev-latest` also keeps the readiness cache key unchanged.
- Jev's cost goes on the ledger as its own `jev` row at the dollars OpenRouter returns in `usage.cost`; the old `typesafe_per_call` price is gone.
- An old auth.json's top-level `typesafe` entry is left in place and never read; nothing deletes a user's secret.

## Tried and ruled out
- The Decisions API (`/api/alpha/decisions`) was not used: it is alpha and its answers add a `type` field and a `refusal` kind; System One needed no code change beyond the URL and key.

## Watch out
- Images need no `TypeSafe-Danger-Zone-Images` header on OpenRouter (checked live, Dec 2026); it is no longer sent.
- OpenRouter's context is 262k tokens, but past about 32KB of text TypeSafe uses its slower, less accurate long-context mode, so JEV_CODE_CAP stays at 30000. An over-limit request still answers HTTP 400 with `max_tokens_exceeded` in the body, which TooBig keys on.
- The reply's `model` is the served snapshot (`typesafe/jev-1.14-20261014`), not the alias sent.

In the code: bin/fc_models.py (JEV_URL, JEV_MODEL, jev_ask), bin/fc_config.py (jev_key), jev/jev_ultrafast/model.py (JEV_URL), jev/jev_ultrafast/__main__.py (usage: jev_calls, jev_in, jev_out, jev_cost), bp/bin/bp.mjs (goal keys).
