# bp

`bp` drives a Chromium over raw CDP, so an agent can explore or test a web app the way a user would.
It is one Node file with no dependencies.
It opens pages, reads what they show, clicks, types, uploads, takes screenshots and records flows.
Verify's e2e stage uses it to launch its own browser (see [docs/verify.md](../docs/verify.md)).

## Install

```sh
ln -s "$PWD/bp/bin/bp.mjs" ~/.local/bin/bp      # from the compose checkout
```

It needs Node 22+ and Playwright's Chromium (`npx playwright install chromium`).
Set `BP_CHROME` to use another build.

`bp launch` prints `up` only after the browser has taken a screenshot of the tab it opened (the launch URL), because the debug port answering says nothing about the compositor: one Chromium build (Chrome for Testing 149 on macOS) answered every call except `Page.captureScreenshot`, and every `bp shot` hung.
A build that cannot is stopped and the next Playwright build is tried (and, for a headless launch without `--ext`, Playwright's headless shell); the launch fails with each reason when none works.
`BP_CHROME` names the only build to try.
A screenshot that gets no answer within `BP_SHOT_TIMEOUT` ms (default 15000) fails with the browser's name and version instead of waiting for ever.
A profile that was used before restores its last tabs, and one of them may still be loading when the debug port answers.
So `launch` checks the tab for its own URL, not whichever page is listed first, and tries again when a capture errors while a tab is not ready.
It calls the build broken only when the capture still fails after `BP_SHOT_TIMEOUT` ms.
It does not switch session restore off: the restored tabs are part of what a reused profile keeps, Chrome has no flag for it, and bp does not rewrite a profile's Preferences.

`launch` never reads the operating system's keychain.
Chrome keeps the key for a profile's cookies and saved passwords there ("Chrome Safe Storage" on macOS), and macOS puts a Keychain dialog on the screen when it does not know the caller.
That is a Chromium build it has not seen yet, which loads no http page until the dialog is answered, and any launch under another `HOME`, where no login keychain is found (compose's own tests run under a temp one).
So every build is started with `--use-mock-keychain` and `--password-store=basic`, the flags Playwright passes: Chrome encrypts with a fixed key, which suits a test profile.
A profile that was first used before this loses its cookies once, so its sites ask for a login again, because Chrome can no longer read what it encrypted with the Keychain key.

## A typical session

```sh
export BP_PORT=9334                               # required: a port only you use
bp launch http://localhost:5173 --viewport 390x844   # the profile persists at /tmp/bp-profile-<port>, so logins survive a relaunch
bp list                                           # find the page id
bp snap <id> --out shots/home.png                 # interactive elements with coordinates
bp clicktext <id> "^Sign in$"                     # or: bp click <id> 1008 301
bp form <id>                                      # which fields are filled
bp record localhost:5173 shots/flow --interval 2000 &   # a screenshot on every change while a human walks a flow
bp kill                                           # stop the Chromium on this port
```

`bp help` lists every command.
Everything except `bp goal` is plain CDP with no model: it does only what you type.

## Time limits and the front tab

Every call to the browser gives up after `BP_CDP_TIMEOUT` ms (default 30000) and the command fails with the name of the call that did not answer, for example `Input.dispatchMouseEvent (mousePressed) got no answer in 6s`.
A mouse event is given 6 seconds at most.
A tab behind another is hidden: its `requestAnimationFrame` stops, so an `eval` that waits for a frame hangs and a screenshot may never come.
So every command that works in a tab (`snap`, `hosts`, `text`, `form`, `clicktext`, `click`, `type`, `key`, `scroll`, `eval`, `upload`, `shot`, `reload`) brings that tab to the front first.
There is no separate `activate` command, because a command that has to be remembered is the one that gets forgotten; `close` and `cookies` do not touch the front tab.
`click` moves the pointer with no button down, presses, and always sends the release, even when the press got no answer, so a page is never left holding a pressed button.
A click that opens a tab prints the new tab's id and url and brings the clicked tab back to the front; use that id as `<sel>` to work in the new tab.

## bp goal

`bp goal <url> "<goal>"` runs compose's [jev](../jev/README.md) against the same Chromium, the same agent verify's e2e cases use.
It prints a line per step and ends with a `JEV_RESULT {...}` line that holds the status, the stop reason and the steps taken.
It exits 0 only when jev reached the goal, so a failed or blocked goal fails the script that runs it.
`--secrets '{"Password": "$E2E_PASSWORD"}'` lets it log in through a form: jev types that variable's value into the field with that label itself, so the value never reaches its model.
It keeps a `BU_NAME` you set, so the caller can end the browser-harness daemon it starts.

## Rules for agents

- Run `bp help` once. Every command prints what it did; read it before the next step.
- `BP_PORT` has no default, and `launch` refuses a port that already has a browser, so you never attach to a browser someone else (the product owner) runs. Pick a port only you use, and use one Chromium per port.
- Get a page id from `bp list` and reuse it. URL substrings also work but can match several tabs.
- Run `bp snap <id>` (or `bp hosts <id>` for content inside shadow roots) before clicking, and again after any navigation: coordinates change with the viewport and scroll.
- Prefer `clicktext` over coordinates when the control has a stable label. Never hard-code coordinates in anything reusable.
- `snap`, `hosts` and `clicktext` read the page with `DOM.getDocument` piercing, so they see open and closed shadow roots, same-process iframes, and cross-site or extension iframes (each one is read through its own session).
  `clicktext` presses the match with a real mouse click at the centre of its box, so a control that needs a user gesture (`chrome.permissions.request`) or sits under an iframe works.
  It fails, and says so, when the match is outside the viewport after scrolling it into view.
- What they still cannot reach: iframes more than 4 cross-site levels deep, an iframe with `display: none`, and user-agent shadow roots (the inside of a `<video>` or `<input>`).
  `text`, `form` and `type --selector` still read the main document (and, for `type --selector`, its open shadow roots) only.
- Never let a flow submit a real form with side effects (a payment, a sign-up, a message). Check `bp form <id>` and a screenshot instead.
- Screenshots and notes go next to the work (`shots/`, `notes/`), with an `index.md` line per screenshot. `bp record` writes that index for you.
- `bp cookies <id> clear` logs the user out of that site. Say so in your report.
- `bp goal` hands control to jev's model. State the stopping point in the goal text, and verify the result with `bp form` and a screenshot; a DONE from the model is not proof.
- If a command fails twice, stop and report what you saw instead of retrying.

## Tests

Run `cd bp && npm test`.
The browser test is skipped when Playwright's Chromium is not installed.
