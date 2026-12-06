---
title: Agents the product owner does not talk to run with no pane in the Herdr app, and a PR links to its Linear issue, not Linear's review page
author: Reggie
date: 2026-12-06
branch: background-agents
id: l-bg0612a1
scope: repo
status: active
src: agent
touches:
  - bin/fc_background.py
  - bin/fc_hc.py
  - bin/fc_fleet.py
  - bin/fc_fleetview.py
  - bin/fc_config.py
  - bin/fc_rex.py
---

## Decided
- With 50 agents drawn at once the window server works hard for no one, so `fleet.background` ("auto": on in the Herdr app and Rex) runs every agent but the engineering manager and `fleet.foreground` (the team lead by default) with no pane.
- In the Herdr app a background agent is an hc terminal without the `herdr.space` label: the window draws nothing for it, and it stays a named agent that crew prompt, read and keys reach.
- In Rex a background agent is a detached block (server API `session.new_block`, no CLI command for it): capture, send and block calls reach it, and show places it beside a placeholder in a new window, then closes the placeholder, since Rex places a detached block only beside a placed one.
- herdr draws every agent it holds, so there only implementers go background (each turn a headless pi); teammates and verify keep their tabs.
- `compose fleet` reads only the project's own files (tasks.json, prs.json, layers.json, pr_text.json); `--live` adds one GitHub GraphQL call per repo, so the Herdr app's compose panel can poll it.

## Tried and ruled out
- Linking a PR to Linear's own review page (`linear.app/<org>/review/<slug>-<slugId>`): the public GraphQL API has no pull request or diff type, and the slugId is not in the attachment metadata. A PR links to the Linear issue its body closes, where Linear shows the PR.

## Watch out
- `hc ls --json` leaves labels out; list terminals with `hc connect` and `terminal.list` to read `compose.*` labels in one call (status there is an object `{app, state}`).
- No tab holds a background agent, so closing tabs or a space leaves it running: `teardown` and `clean` end them by name (fc_background.close_background), and a live one keeps the space open on `clean`.
- `herdr-app do terminal.park` takes the pane away and drops `herdr.space` but keeps every other label; `hc label <t> herdr.space=<space>` gives it a tab again.

In the code: fc_fleet.background(role), fc_background.agent_labels / teammate_labels / close_background, fc_hc.start(background=, labels=), fc_hc.show / hide. The panel is a personal Herdr app mod at ~/.config/herdr-app/mods/compose.
