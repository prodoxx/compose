---
title: "In the Herdr app the engineering manager's pane gets its name from compose through the app's pane.rename, because the app titles a pane by its name and draws n…"
author: Reggie
date: 2026-12-09
branch: herdr-app-pane-name
cost: { minutes: 4, tokens: 220795 }
id: l-e0b54aa2
scope: repo
status: active
src: agent
touches:
  - bin/fc_hc.py
  - bin/fc_fleet.py
  - docs/hosts.md
---

## Decided
- In the Herdr app compose now names the engineering manager's pane `manager: <slug>, ...` with the app's `pane.rename` command, next to the `compose.manager` label it already set. The label alone was invisible: the pane header shows the pane's name, then the terminal's name, then the program, and the manager's terminal has no name because the product owner opened it as a plain shell.
- A second label, `compose.named`, keeps the name compose gave. The pane is renamed only while it differs from the manager label, so the name is given once and a name the product owner gives the pane afterwards stays until the manager's projects change.
- `name_manager` makes sure of the pane's name on every call (each `init`, claim and `crew start`), not only when the label changes, so a pane labelled before this change, or while no window was open, gets its name at the next one.

## Tried and ruled out
- Renaming the terminal: hc has no command for it, a name is only given at `hc run --name`.
- Writing the app's layout document through hc's `doc.set`: it is the app's own format, and `pane.rename` is the command the app offers for this.
- Keeping a name the product owner gave the pane before compose named it: the app's command line does not say what a pane is called (`herdr-app ls` prints the terminal's name, not the pane's), so compose cannot tell and replaces it.

## Watch out
- `pane.rename` goes through the app's window on the Mac compose runs on. A manager on another Mac is named by the window there; with no window open there nothing is renamed until one is.
- From the Mac whose window shows another Mac's terminals, the same code works with the address `machine/t2`: the window lists the pane as `machine/p...` and the name is shared through that Mac's core.

In the code: bin/fc_hc.py `show_manager`, `set_manager_label`; bin/fc_fleet.py `name_manager`; docs/hosts.md.
