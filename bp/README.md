# bp

`bp` drives a Chromium over raw CDP, so an agent can explore or test a web app the way a user would.
It is three Node files in `bp/bin/` (`bp.mjs`, `remote.mjs` and `record.mjs`) with no dependencies.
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
bp form <id>                                      # which fields are filled; a react-select counts by the value it shows
bp record localhost:5173 shots/flow --interval 2000 &   # a screenshot on every change, in every matching tab, while a human walks a flow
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
A command holds a lock on its tab while it clicks, so two `bp click` commands run at the same time on one tab never interleave their presses and releases: the page gets both clicks, one after the other.
Each of them names only the tabs its own click opened.
`click` and `clicktext` take `--times <n>` (1 to 20) and `--gap <ms>` (0 to 10000, default 0) to send several clicks in one command.
Each is a whole move, press and release, and the nth one carries `clickCount` n, so `--times 2` is a real double click and the page gets a `dblclick`.
The tab is checked for new tabs once, after the last click: `bp click <id> 150 80 --times 2 --gap 100`.
If a click fails, the error says how many of the clicks were delivered.
Use this, not two parallel commands, to test a double click or a fast repeat click.

## A browser host

A headed browser takes the keyboard focus on the Mac where it opens.
A browser host is a second Mac that shows the browser instead, so no window opens on the working Mac, the Mac where you and `bp` run.
The browser on a browser host is a headed Chromium on a real machine, so a site treats it as a person's browser.

It is off by default.
With nothing set, `bp` behaves as it did before and runs no SSH.
The product owner sets it with compose:

```sh
compose browser                 # the browser host and its state, then the list
compose browser list            # every machine you could pick, by the name to type
compose browser <machine> [--install]   # set that machine up, check it, then make it the browser host
compose browser off             # no browser host: hand tests run on this Mac again
```

The setting is the key `browser_host` in `~/.compose/config.json`.
`BP_HOST` overrides it for one command, and an empty `BP_HOST` (`BP_HOST= bp launch`) means no browser host.

With a browser host set:

- `bp launch` without `--headless` opens the browser on the browser host and never opens a window on the working Mac.
  `bp launch --headless` always runs on the working Mac.
- Every other command, `list`, `snap`, `click`, `shot`, `record`, `goal` and the rest, is used as before.
  `bp` stays on the working Mac, so screenshots and recordings land there.
- All of the remote browser's traffic goes through the working Mac.
  So every `localhost` port there works, with the `localhost` origin, and so do outside sites, over the working Mac's network.
- The debug port has the same number on both Macs, so `BP_PORT` has to be free on the browser host too.
- `--profile <dir>` (or `BP_PROFILE`) and `BP_CHROME` mean paths on the browser host.
  A relative `--profile` lives in the session directory on the browser host and is removed with it by `bp kill`, so a throwaway run leaves nothing there.
  It may not be the session directory itself (`.` or `./`), climb out of it (`..`), or be named `owner`, `ext`, `uploads` or `start.log`.
  An absolute path, or one starting with `~/` (the browser host's home), persists.
  An absolute path the browser host's user cannot make there, such as one in this Mac's home, is refused before any browser starts.
  With no `--profile`, the profile persists at `/tmp/bp-profile-<mac>-<port>`.
  `<mac>` is a stable id of the working Mac: its login name plus a short hash of its hardware UUID, not its short host name, which changes with the network.
- `--ext <dir>` (or `BP_EXT`) is a directory on the working Mac.
  A path that does not exist or is not a directory fails before any SSH runs.
  It is copied to the browser host at `launch`, and an extension that is rebuilt later needs `bp kill` and `bp launch` to be copied again.
- `bp upload` takes one regular file, never a directory or a path such as `/`.
  It copies the file to the browser host first, then sets the file input to that copy.
  A copy that fails exits 4 with reason `lost`: run the command again, and if it keeps failing, `bp kill` then `bp launch` starts a new session.
- `bp kill` ends only the browser its own session started, closes the connection and removes the session's files on both Macs.
  It never stops, reuses or attaches to a browser on the browser host that it did not start.
  It works too when the session file is gone.
- While a session's browser is open on the browser host, the terminal pane `bp launch` ran in is marked in the Herdr app, Rex and herdr, so the product owner sees that a hand test runs on the other Mac.
  bp asks compose for the mark (`compose browser --mark <host>`), keeps the pane's id in the session file, and has it taken off when `bp kill` ends the last session of that pane.
  Without compose beside bp, outside those terminals, or when that call fails, bp works the same and nothing is marked.
- `bp host [--install]` checks the browser host without starting a browser and prints its state, one fact per line.
  `--install` also downloads Chromium onto a browser host that has none.
  `BP_HOST_TIMEOUT` is how many ms the whole check may take (default 45000, and 870000 with `--install`).
  When that passes, it exits 4 with reason `unreachable`, says the check did not finish in time, and closes the connection it opened.
  With `BP_PORT` set, it also checks that port on the browser host.
  This Mac's own live session on that port is reported on the port line and the check still ends `ok` with exit 0; `bp launch` on that port fails with `own-session`.
- A launch on the working Mac (`--headless`, `BP_HEADLESS=1`, or no browser host) refuses a port that still has a browser host session file and says to run `bp kill` first.
- When a browser stops answering, bp reopens the connection once, on the same port.
  If that fails, the command exits 4 with reason `lost`.
- One bp command at a time opens or ends a port's connection: they take the lock `/tmp/bp-lock-<port>` (a file with its owner's pid; one whose owner is gone is taken over) and wait for each other, up to `BP_LOCK_WAIT` ms (default 120000), then exit 4.
  A launch holds it from opening the connection until the session is written, so a reopening in another command waits, finds the new browser answering and leaves its connection alone.
- A launch, under that lock, ends every `ssh -fN ... ControlPath=/tmp/bp-ssh-<port>.sock` master of the port except the one holding the socket (the pid `ssh -O check` reports), and `bp kill` ends them all with the connection: a master that lost a race logs in with no socket and nothing else could end it.
- A launch checks that the SOCKS path listens on the host before it prints `up`; if it does not, the launch ends the browser it started and exits 4.
  The page state is gone with the session: `bp kill` then `bp launch` starts a new one.

`bp` never falls back to headless or to a window on the working Mac when the browser host cannot be used.
It stops with one of two exit codes and a last line `reason: <code>` on stderr.
A launch whose first screenshot fails is exit 1, as on the working Mac.

| Exit | Reason | What happened |
|---|---|---|
| 3 | `approval` | Tailscale wants the product owner to approve the login. `bp` prints the link. |
| 4 | `unreachable` | The browser host does not answer. |
| 4 | `no-desktop` | The SSH user is not logged in at the browser host's desktop. |
| 4 | `no-chromium` | No Playwright Chromium on the browser host. |
| 4 | `port-taken` | `BP_PORT` is held by a browser that is not this session's. |
| 4 | `own-session` | An earlier session of this Mac is still running on that port. `bp kill` ends it. |
| 4 | `lost` | The session's connection could not be reopened, or a copy into the session (an upload, an extension) failed. |

`BP_SSH_TIMEOUT` is how many ms `bp` waits for the connection (default 15000).
After exit 3, `bp` leaves one background connection waiting for the approval for `BP_APPROVAL_WAIT` seconds (default 1800, `0` leaves none).
It starts no second one for the same browser host while the first is still waiting.
`BP_SSH` names the ssh program (default `ssh`).

Files on the working Mac, per port:

- `/tmp/bp-remote-<port>.json` is the session file: the host, the connection, the proxy and the session's directory.
- `/tmp/bp-ssh-<port>.sock` is the shared SSH connection, and `/tmp/bp-lock-<port>` the lock of whoever is opening or ending it.

Files on the browser host:

- `/tmp/bp-session-<mac>-<port>/` holds the mark that says which Mac and port started the browser, what the browser printed when it started (`start.log`), the copies of `--ext` directories and uploads, and a relative `--profile`.
- `/tmp/bp-profile-<mac>-<port>` is the default profile.

Verify's e2e stage never uses the browser host: it launches its own browser on the working Mac.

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
  `eval <id> <js> --closed` also puts `globalThis.__bpClosed` in the page, a `WeakMap` from each shadow host to its root, so the JS can walk a closed root with `el.shadowRoot || __bpClosed.get(el)`; `compose figma match` measures that way.
  `text`, `form` and `type --selector` still read the main document (and, for `type --selector`, its open shadow roots) only.
- Never let a flow submit a real form with side effects (a payment, a sign-up, a message). Check `bp form <id>` and a screenshot instead.
- Screenshots and notes go next to the work (`shots/`, `notes/`), with an `index.md` line per screenshot. `bp record` writes that index for you.
- `bp record <url-substr> <dir>` watches every page tab whose URL holds the substring (`""` is every tab), tabs opened after it starts included, and `--exclude <regex>` drops URLs.
  It never brings a tab to the front, so it can run beside a person or another agent working in the browser.
  Each `index.md` line is `HH:MM:SS 003.png [tab id] url | title`: the tab id is the one `bp list` prints, so a frame traces back to its tab.
  A folder that already holds frames is continued: the numbering goes on after its highest `NNN.png`, so a second record never overwrites the first one's frames.
  A tab that does not answer a screenshot within 4 seconds (a hidden one may not) is skipped until it does.
  It ends by itself once its browser is gone (`bp kill`, a crash), and it follows a new browser that answers on the same port.
  When none answers it prints `error: the browser on :<port> is gone and no new one answers there; recording ended after <n> frames` on stderr and exits 1, the exit code of any bp command that fails; stopping it with Ctrl-C or a signal is not a failure of the browser.
  It never reopens the shared connection, which belongs to the `bp launch` or `bp kill` that is changing it, so a record nobody stopped never outlives the browser it watched.
- A switch (`--headless`, `--closed`, `--install`, `--help`) takes no value, so `bp launch --headless <url>` opens that url.
- `bp cookies <id> clear` logs the user out of that site. Say so in your report.
- `bp goal` hands control to jev's model. State the stopping point in the goal text, and verify the result with `bp form` and a screenshot; a DONE from the model is not proof.
- With a browser host, exit 3 means Tailscale wants the product owner's approval.
  Pass the link `bp` printed to the product owner, ask them to open it, and run the same command again after they have.
- With a browser host, exit 4 means it cannot be used or the session was lost.
  Pass the message and its `reason:` line to the product owner and ask what to do.
  Do not run headless or on the working Mac on your own: `bp launch --headless` or `BP_HOST= bp launch` only on their word for that test.
  Under away or yolo the recommendation stands in for their word, and the report says "ran headless, browser host not available".
- If a command fails twice, stop and report what you saw instead of retrying.

## Tests

Run `cd bp && npm test`.
One file: `npm test -- test/bp.test.mjs`.
No test ends a process: not the test, not a stand-in, and not bp while it is under test.
So nothing that needs a process to be stopped is tested here: `bp kill`, a launch, a tab command against a browser, a time limit that makes bp end its ssh.
Those are checked by hand, with a browser host on the real machines.
Do not add a test that sends a signal or leaves a process behind.
On top of that, `npm test` starts the tests inside a macOS sandbox that lets a process signal the test run's own processes and nothing else (`fixtures/sealed.mjs`).
Run directly with `node --test`, they refuse.
They need macOS, and they cannot run inside another tool's sandbox, because a sandbox cannot be opened inside another.
