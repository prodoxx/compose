---
title: "A hand test on the browser host is shown on the pane that launched it, and bp asks compose to mark it"
author: Reggie
date: 2026-12-07
branch: hand-test-mark
cost: { minutes: 15, tokens: 340060 }
id: l-ae3a26a2
scope: repo
status: active
src: agent
touches:
  - bp/bin/bp.mjs
  - bp/bin/remote.mjs
  - bin/fc_browser.py
  - bin/fc_rex.py
  - bin/fc_hc.py
  - docs/hosts.md
---

## Decided
- While a bp browser is open on the browser host, the pane `bp launch` ran in carries a mark, so the product owner sees in the Herdr app, Rex and herdr that a hand test runs on the other Mac.
- bp starts it, not a watcher: bp is the only one that knows the moment a browser opens there and the moment `bp kill` ends it. bp calls `compose browser --mark <host>` after the launch, keeps the pane id compose prints in its session file, and calls `compose browser --unmark <pane>` at kill when no other session records that pane.
- compose owns how each host shows it, picked by the shape of the pane id, because `bp kill` may run in a pane of another host than the launch: the Herdr app gets the label `compose.browser=<host>`, Rex gets ` · hand test on <host>` at the end of the block's label, herdr gets the pane token `browser=<host>` from source `compose-browser`.
- The mark goes on any pane, also one compose did not start (a plain Claude session that runs bp).
- The call is best effort with a 15 s limit: no compose beside bp, no terminal host or a failed call changes nothing about the launch or the kill.

## Tried and ruled out
- The existing pane tokens (`fc_fleet.pane_label(tokens=...)`) for Rex: Rex's `pane_label` never clears a token, and on a block with no agent name (the manager's `manager: <slug>`, a plain `shell`) it replaces the whole label with the tokens. The mark is therefore its own last part of the label, and every reader of a Rex label (`name_of`, `pane_label`, `manager_label`, `manager_panes`) takes it off first while every writer puts it back.
- A watcher that polls bp's session files: `compose watch` does not always run, and Rex has no panel to draw from a poll.

## Watch out
- The Herdr app draws the mark only through the compose panel, which is not in this repo: `~/.config/herdr-app/mods/compose/` (`data.js` reads `compose.browser`, `tree.js` draws the banner and the line under the agent, `agents.js` the line on the card). A copy from before the change is in `~/.compose/backups/herdr-mod-compose-2026-12-07/`.
- The panel redraws a few seconds after the label changes, so a picture taken in the same second still shows the old state.
- A session that is never killed keeps its mark. `compose browser --unmark <pane>` takes one off by hand.
- `fc_watch.load_lines` still uses `pane_label(tokens={"load": ...})` on the manager's pane, so on Rex it has the two faults above. Not fixed here.

In the code: bp/bin/bp.mjs `tellCompose`, `unmark`, `launchRemote`, `cmds.kill`; bp/bin/remote.mjs `paneInUse`; bin/fc_browser.py `show`, `cmd_mark`; bin/fc_rex.py `split_browser`, `with_browser`, `show_browser`; bin/fc_hc.py `show_browser`; docs/hosts.md "What each host shows".
