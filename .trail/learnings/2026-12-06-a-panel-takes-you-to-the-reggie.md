---
title: A panel takes you to the engineering manager even when it runs in another terminal app
author: Reggie
date: 2026-12-06
branch: main
cost: { minutes: 1, tokens: 2031 }
id: l-14f69e6f
scope: repo
status: active
src: agent
touches:
  - bin/fc_fleetview.py
  - bin/fc_host.py
---

## Decided
A question on the waiting list, and a PR, are answered in the chat of the project's engineering manager, so the Herdr app's panels take the product owner to that pane.
The manager is found from compose's own record of who drives the project, not from where the panel runs: the product owner's managers often sit in Rex while they look at the panels in the Herdr app.
compose does the jump, because only it knows every host: it focuses the manager's pane in its host and brings that app's window forward.
The record's session id tells the host by its shape, since another session's environment cannot be read.
A manager whose session has ended gets a new one started from the panel: Claude in the repository with a first message naming the project.

## Tried and ruled out
Finding the manager by the `compose.manager` label alone: only terminals of the Herdr app carry it, so every real question (their managers were in Rex) had no place to go.
Finding `rex` only through `REX_BIN_DIR` or PATH: a panel's command runs outside any Rex terminal and has neither, so Rex looked not installed while it was running.

## Watch out
Rex.app takes a session switch from its CLI (`rex do session.select`) only with Remote Control on (its Settings, under General).
Without it compose asks the app through its own AppleScript `show` (`fc_rex.app_show`), which needs no setting and also brings Rex forward; AppleScript names a session `<host id>/session:<id>`, so the script matches the end of the id.
Only when that fails too does the command's `why` name the session to pick.
macOS asks once per calling app whether it may control Rex (the Herdr app's panel and a terminal inside Herdr count as two apps), and holds every script request to Rex while that question waits on screen, so a request that times out means the question is unanswered, not that Rex is stuck.
Do not probe it with System Events window queries or `screencapture`: each raises its own permission question on the person's screen.
`fc_rex.live` says the block still exists, not that Claude still runs in it.
`compose waiting` in a new session leaves out projects whose record names another session, even an ended one, so a new manager must name the project (`--project`).

In the code: `fc_fleetview.manager`, `fc_fleetview.show_manager`, `compose fleet --state` (`manager`), `compose fleet --show-manager --project <slug>`, `fc_host.kind_of`, `fc_host.rex_bin` (`REX_BUNDLED`); the panels are in `~/.config/herdr-app/mods/compose/act.js`.
