# Terminal hosts: herdr, the Herdr app, Rex

compose shows its fleet in the terminal host the session runs in.
Every agent is a pane there, named so you can find it, and you can type into any of them.
Three hosts are supported, and compose tells them apart by the variables each sets in its terminals.

| Host | How compose knows | The session's id | The CLI compose drives |
|---|---|---|---|
| [herdr](https://herdr.dev/tui/), the TUI | `HERDR_ENV=1` with `HERDR_SOCKET_PATH` | `HERDR_PANE_ID` | `herdr` (the one `HERDR_BIN_PATH` names, which herdr sets, else on PATH; [herdr.md](herdr.md)) |
| the [Herdr app](https://herdr.dev) | `HC_TERMINAL_ID` with `HC_TERMINAL_SOCKET` | `HC_TERMINAL_ID` | `hc` (herdr-core runs the terminals) and `herdr-app` (the window) |
| [Rex](https://www.superlogical.com/rex) | `REX_BLOCK` (`REX_SESSION` is not needed) | `REX_BLOCK` | `rex` (in `REX_BIN_DIR`, which Rex sets, else on PATH, else the copy Rex.app keeps for its server, so a command run outside a Rex terminal still reaches it) |

herdr is checked first: a herdr pane that runs inside the Herdr app or Rex is still steered through herdr.
`COMPOSE_HOST=<herdr|hc|rex>` names the host for a session whose variables were lost, and `COMPOSE_NO_HERDR=1` makes every host headless.
Outside every host, each command runs headless, as it always did.
`compose status` names the host in its engineering manager lines (`the Herdr app pane t7`, `Rex pane block:...`).

## One command set

No session needs the host's own CLI.
The commands below do the host's work and read the same in each:

| Command | What it does |
|---|---|
| `compose crew prompt --project <slug> --role <role> "<text>"` | types a prompt into a teammate, as the product owner would; `--agent <name>` reaches any live agent of the host (an implementer `<slug>-NNN`, a test writer) |
| `compose crew read --project <slug> --role <role> [--lines N]` | prints the last lines of its pane (60 by default); an agent blocked on a dialog shows its screen, the dialog included |
| `compose crew keys --project <slug> --role <role> esc` | presses keys in it, `esc` to stop its turn |
| `compose crew focus --project <slug> --role <role>` | takes you to its pane |
| `compose crew list --project <slug>` | every teammate with its last report and the status the host reports; a blocked one gets a `waits at:` line naming its dialog |

A refusal names the reason: `agent_blocked` when the agent waits at a dialog (the message names the dialog; answer it with `crew keys` first), `agent_not_found` when nothing of that name is live.
`crew prompt` and `crew keys` both refuse an agent at a trust question, a sign-in, the bypass warning or a file-imports question: only the person answers those, in the Compose app or in its pane.
In Rex a pane whose program reports an `error` state (a turn that ended on an API error, which asks for a message) takes a prompt; a pane that reports `blocked` refuses it, and `crew prompt --force` types into it anyway for a pane that shows no dialog.
In Rex `crew prompt` checks that a turn started after the text and Enter: when none did it presses Enter once more, and when still none it fails with `agent_prompt_stalled` and says the text may sit unsent in the box, never `prompted`.
`crew read` says `the host did not answer ... try again` when a Rex call failed or timed out during the lookup, and `no live agent` only when Rex answered and the agent was not there.
`crew keys` presses key names only: it cannot type a message, and it says so when the host refuses words.
Inside herdr you may still use `herdr agent prompt <name> "..."` and `herdr agent read <name>` directly; inside the Herdr app `hc send <name> "..."` and `hc read <name>`; inside Rex `rex send` and `rex capture`.
Read the host's own guide before that: `~/.claude/skills/herdr/SKILL.md`, `hc --skill`, or `rex skill show`.

## What each host shows

The layout is the same idea in each: a space per project, a tab per teammate, one `implementers` tab with a pane per running task, and a `verify` tab.

| compose | herdr | the Herdr app | Rex |
|---|---|---|---|
| the project's space | a worktree space grouped under the repo's space, or the space compose was started from | a space named `<parent> › <project>` after the space compose was started from, placed right after that space and its other projects, its terminals in the project worktree | a session labelled `<parent> › <project>` after the session compose was started from, placed the same way |
| a teammate's tab | a tab holding the agent, started by `herdr agent start` in its shell | a tab holding the agent's terminal (`hc run --name <agent>`), named for the teammate | a window named for the teammate, one block running the agent |
| an implementer's pane | a split of the `implementers` tab | a terminal placed in the `implementers` tab by its labels | a split of the `implementers` window |
| the agent's name | herdr's registered agent name | the hc terminal's name | the first part of the block's label: `<name> · <title> · <state>` |
| the agent's status | herdr's detection | what the program reports over OSC 7501 | what the program reports over OSC 7501 |
| state and cost on a pane | herdr's pane metadata (`attempt 2/3`, `cost=$0.01`) | labels on the terminal (`hc get <name>`: `compose.state`, `compose.cost`) | the block's label |
| the verify stages | one pane per stage, each reported by compose | one pane running `compose stages`, the stages read from the verify's hold file | the same |
| the engineering manager's pane | labelled `manager: <slug>, ...` | the pane's name, and the terminal's `compose.manager` label | the block's label |
| a hand test on the browser host | the pane's token `browser=<host>` (source `compose-browser`) | the terminal's `compose.browser` label, which a panel can draw | the block's label ends ` · hand test on <host>` |

The hand-test mark is on the pane a `bp launch` ran in, from the moment its browser opens on the browser host ([cli.md](cli.md#browser-host)) until `bp kill` ends that pane's last session there.
Any pane gets it, also one of an agent compose did not start.
A session that is never killed keeps its mark; `compose browser --unmark <pane>` takes one off by hand.

Claude Code, pi (1.3 and later) and Codex report their status over OSC 7501, so the Herdr app and Rex show a teammate `working`, `idle`, `blocked` or `done` as herdr does.
Grok 1.0.52 and later reports over OSC 7501 too, as other tools record it; compose has not seen that here.
A program that reports nothing (a plain shell) has no status; compose then judges by its reports and its process.

The Herdr app and Rex list spaces flat, so the `<parent> › <project>` name and the placement stand in for herdr's worktree grouping; a project started from another project's space goes under that space's parent.
In the Herdr app the window is a view: agents started while it is closed keep running under hc and are reachable by name, and they have no space or tab until the window opens.
In Rex a block's label is the agent's identity, so a label you change by hand loses compose its agent; rename the window instead.
compose keeps the id of the project's Rex session in `.compose/<project>/results/rex.json` and, when compose made the session for the project (`made`), names it back when something renamed it.
A session compose found by its label (the one several engineering managers run in, say) is never renamed or killed.
It is taken for the project's only when one of its blocks runs in the project's repo, and the Herdr app's space only when its folder is in that repo: two projects in different repos may have the same slug, and neither's clean, abandon or `crew start` sees the other's windows and agents.
`compose clean` closes the project's own windows in it, and ends a session only when compose made it for the project and it holds no manager pane, no pane `clean` runs in and no other project's agent.
Rex's SessionStart hook tells every Claude Code session to name its session after its task, so a teammate would rename the shared project session.
Every teammate compose starts in Rex is told not to: crew teammates (Claude Code, pi, Codex and Grok) and the pi implementers of a run.
A rename that happens anyway is undone by the next `rex` call of any compose process that works in the project (`run`, `verify`, `crew` and `watch`), at most 5 seconds after the one before it.
A teammate that compose did not start, such as a subagent a team lead's own session spawns, is not told, but its rename is undone the same way.

herdr types a teammate's command into its tab's new shell, and until that shell has started its line editor the tty keeps only 1024 bytes of a line (herdr 0.9.5 answers `agent_start_input_failed`, which compose retries; 0.9.3 dropped the rest without a word).
A Claude teammate's `--settings` and its MCP deny list grow with the machine, so they go in `.compose/<project>/results/crew/<name>.settings` (the deny list as `permissions.deny`, which Claude Code applies as it does `--disallowedTools`) and the typed command carries only the path.

## Background agents

With `fleet.background` on ([config.md](config.md#background-agents)), "auto" in the Herdr app and Rex, only the engineering manager and the roles in `fleet.foreground` (the team lead by default) get a pane.
Every other agent compose starts runs in herdr-core with no pane: `hc run` without the `herdr.space` label, so the window draws nothing for it.
It carries `compose.space` instead, and labels naming its project, role, workspace and Linear issue: `compose.project`, `compose.role`, `compose.workspace` (the one compose was on when it started the agent), `compose.issue`, `compose.issue_title`, `compose.issue_url`, and `compose.worktree`.
`hc ls` leaves labels out, so compose lists the terminals through core's own API (`hc connect`, `terminal.list`), one call for every agent.
It stays a named agent: `compose crew prompt`, `crew read` and `crew keys` reach it, the watch reads its screen, and its status is what it reports over OSC 7501.
`compose crew focus` gives it a tab of its own in the project's space (`hc label <t> herdr.space=<space>`), and the window's `terminal.park` takes the tab away again with the agent still running.
A teammate that stops at a dialog before its brief gets a tab at once, so there is somewhere to answer it.
No tab holds a background agent, so `teardown` and `clean` end them by name: an implementer and the verify follower always, a teammate once it reported `done` (or with `clean --force`), and the team lead only on `clean`.
A background agent still running keeps the project's space open on `clean`, as a teammate's open tab does.

In Rex a background agent is a detached block: compose makes it with the server API's `session.new_block` (the CLI has no command for it), so it runs in the project's session, in no window, and Rex draws nothing for it.
`rex block ls` lists it with `placement` `detached`, and `capture`, `send` and `block call` reach it as they reach any block, so prompts, reads and status work as before.
`compose crew focus` places it in a window of its own named after the agent: Rex places a detached block only beside a placed one, so compose opens the window with a placeholder and closes that once the block is in.
`session.detach_block` takes it out again, still running.
Rex has no labels besides the block's own, so its panel-free listing is `compose fleet` and `compose status`.
herdr draws every agent it holds, so there only implementers go without a pane: each turn runs as a headless pi.

The compose panels in the Herdr app read those labels live, and `compose fleet --json --live --state` for each project: its stack (every PR's number, repo, title, risk and summary, with the Linear page of the issue it closes), its stories, what waits on the product owner, the run, the last verify and the cost.
The same state holds four fields for the Mac app.
`stage` is the step the feature is at (`shape`, `plan`, `design`, `build`, `review`, `verify` or `ship`), with its `index` from 0 to 6, a `note`, and whether it `waits` on the product owner.
A feature is in `build` from the moment its first task runs, and in `verify` while a `compose verify` or a verify teammate works on it, even with tasks still unbuilt.
`team` lists who is on the project, each with a `role` (`lead`, `planner`, `designer`, `tests`, `builder`, `verify` or `other`), a `name`, a `count`, a `status` (`needs_you`, `stuck`, `working`, `paused`, `done` or `idle`; one who asked or is blocked is `needs_you` only when that reaches the product owner, as in the waiting list, and `stuck` when it waits on the team lead), what it is `doing`, `since` when, and its `session` (the last two `null` when it has none).
The tasks running now are one `builder` entry for each machine with their `count`, the paused ones likewise, and each failed task one of its own that is `stuck`; a task nobody works on (held, blocked, not started) is not on the team.
A teammate or implementer compose stopped because the Mac is overloaded is `paused`, not `working`, and a `paused` designer or verify teammate still holds the `stage`.
Every entry also has `tasks`, `[]` for every role but `builder`, where it has one element for each implementer the entry counts, in the board's order.
Each element has the task's `id`, its Linear `issue` (`""` when it has none), its `title`, the `attempt` it is on, `since` when it started (`null` when unrecorded), and `agent`, the name compose gives its agent in the terminal host.
`agent` is a name, not a claim that the agent runs: an implementer that runs headless, or on another machine, has none by that name.
A `builder` entry also has `machine`: the `id` that `compose fleet --machines` gives the machine its implementers work on, `null` for this Mac.
A running `compose verify` is a `verify` entry with no name, unless a verify teammate is listed already.
A hand tester (`handtest`, `handtest-qa`) counts as a verify teammate, and a role with a suffix as its family: `planner-895` is a `planner`, `design-003` a `designer`.
Each story also has a `team`, with entries shaped as the project's, and `waits`.
An implementer is on the story that is the parent of its task's issue, grouped per story as `team` groups the whole board.
A test writer is on the story of the task it writes for, unless it is `done` or `idle`.
Nobody else is on a story: compose records none for a team lead, a planner or a designer.
`waits` is true when an open question that stops work is on the story or on an issue under it; a question on the feature marks no story.
When this cannot be worked out, `team` is empty and `waits` is false.
`product` is the `name` and `url` of the repo's Linear project, or `null` when the repo links none.
`verify` also lists the `stages` its last round ran, each with a `name` (`checks`, `browser`, `review`, `criteria`, `design` or `layers`, in that order), a `result` (`passed`, `failed` or `unsure`), and how many were `bad` of its `total`.
`unsure` is only for `criteria` that were doubted and failed nothing, and a damaged file gives no stages.
Each waiting item also says `by`, the role that raised it (`other` for a teammate that fits no other role, as in `team`, `""` when no teammate did or its record is gone), and its `options`, the recommended one first (empty when it has none).
The go for a push and a payment halt carry no `recommendation` here: it is a command, which the manager reads in `compose waiting`.
A `go` item's options are `Go` and `Not yet`, and a `confirm` item's is `Confirm` alone: a change to a decision is typed.
`compose fleet --manager <session>` prints only the projects that engineering manager session drives, and the flag repeats for more sessions.
The other projects are not read, so a panel that shows a few managers polls it cheaply in a repo with many projects.
A project with no manager record never matches.
`--repo` repeats too, so one call reads every repository a panel shows, and each may be any folder in a checkout or a worktree, such as an agent's working folder.
A folder in no repository adds nothing, one that is gone or that git cannot place is left out as below, and `--project` is refused with several.
A project or a repository that cannot be read, or one of several repositories that takes over 10 seconds, is left out and hides no other.
With `--json`, `left_out` beside `projects` lists each, for one repository too unless `--project` names one of its projects: `asked`, a `--repo` it was asked through (one entry for each), `project`, its name or `null` for the whole repository, and `why`.
A panel should keep what it showed of those until a read answers them again.
Each project says in `asked` which `--repo` led to it, exactly as it was given.
Folders of one repository print its projects once: `asked` is the first of them and `asked_too` lists the others.

`compose fleet --machines` prints how this Mac, the browser and verify hosts and the machines managers build on are doing, for a panel to poll; it writes nothing and moves no load hold.
The browser and verify hosts are those `config.json` names, at its top level or in the active workspace, with `BP_HOST` in the environment in place of the browser host: one that only a project's verify.json sets is not listed.
The machines managers build on are all those a choice in `managers.json` names ([the managers](config.md#the-managers)), this Mac left out.
A machine's `id` is the one those records hold, so that it stays the same when the config names the machine another way, else its host without the user.
`uses` says what compose sends to a machine, any of `browser`, `verify` and `build`: one that is named for several is listed once.
Each machine has a `state`: `online`, `offline` (Tailscale says so, with `last_seen`; it is not contacted) or `silent` (ssh failed or took over 6 seconds).
Its `cores`, `load` and `memory` are `null` when they were not read.
`marks`, `guard` and `busiest` are this Mac's alone, since compose guards the load nowhere else.
`guard` is also `null` for this Mac when compose's own load files cannot be read, and `busiest` when there is no such program or it could not be read within a few seconds.
A name from `~/.ssh/config` is matched to its Tailscale machine by the `HostName` it has there, and a `.local` name by its first label, so an offline one is not contacted under those names either.
A host Tailscale does not know by its name or address (one on a LAN address, say) is tried over ssh even when it is off, and so is every host while Tailscale gives no answer: one that is off is then `silent`, not `offline`.
The command takes at most about 13 seconds, however slow a machine or this Mac is.
Every call tries to log in to each host that Tailscale does not call offline, so poll it once a minute at most.

Linear's public API does not give a pull request's own review page, so a PR links to its issue, where Linear shows the PR.
The panels show one scope at a time, so work and personal projects stay apart: a workspace (its repos from `compose fleet --workspaces`, its agents by their `compose.workspace` label), the Herdr space shown (the projects whose agents or engineering manager are in it), or everything.
They open on the active workspace.
What waits on the product owner is answered in the chat of the project's engineering manager, so each item, and each PR, goes to that pane.
The state names the session (`manager`), which may sit in another host: for one in Rex the panel runs `compose fleet --show-manager --project <slug>`, which focuses its block and brings Rex forward.
Its `herdr` is the name of the herdr session the manager's pane is in (`default` for herdr's unnamed session), `null` for a record made before compose kept it or outside herdr.
Each herdr session numbers its panes from `w1:p1`, so a program showing one herdr session should list a project under a pane only when this name is that session's.
Rex.app takes that switch from the CLI only with Remote Control on (its Settings, under General), so without it compose asks the app through its own AppleScript `show`, which needs no setting, only macOS's one-time permission for the calling app to control Rex.
The first time, macOS asks whether the calling app (Herdr, a terminal) may control Rex; until that is answered the request waits 20 seconds, then Rex comes forward on the session it showed last and the command says what to allow.
A project whose manager's session has ended gets a new one: Claude in the repository, in a tab named `manager: <slug>`.

## `compose stages`

herdr draws every verify stage on a pane of its own.
The Herdr app and Rex show programs, so there compose opens one pane in the project's `verify` tab running `compose stages --repo <wt> --project <slug>`: it follows the verify, prints one line per stage change, and reports its own status over OSC 7501, so the host's agents list shows the verify working, blocked on a failed stage, or done.
It exits 1 when a stage failed, and the pane stays to read, as herdr's does.

## Bare `compose`

`compose` with no command, on a terminal outside every host, opens the host this machine has: the Herdr app when `hc` and `herdr-app` are installed, else the herdr session `compose`, else Rex.
It prints one hint line (`open Herdr, run claude in a tab and type /compose`), then you run `claude` in a pane there and type `/compose`.
When none is installed it prints herdr's install line and `or run compose setup`, and exits 1.

## Limits

- The Herdr app's own agents list shows the terminal's title, not compose's state label, and leaves out background agents; the compose panel shows both, and `hc get <name>` shows the labels.
- The Herdr app titles a pane by its name and draws no label, so compose also names the engineering manager's pane `manager: <slug>, ...` (the app's `pane.rename`).
  The app does not say what a pane is called, so a name the product owner gave that pane before compose named it is replaced; one they give it afterwards stays until the manager's projects change.
  The name is given through the app's window on the Mac the manager runs on: while no window is open there the pane keeps its old title, and the next `init` or `crew start` names it.
- Rex's `rex wait` waits only for a program to exit, so compose polls a block's reported status while it waits for a turn, every 2 seconds.
- A pane that has `REX_BLOCK` but no `REX_SESSION` is still a Rex pane.
  compose finds the session it runs in from the block (`rex block inspect`) to place the project's session under it, and names the project's session plainly when that fails.
- compose runs every `rex` call without the terminal's `REX_SESSION` and `REX_BLOCK`: Rex scopes a block id to `REX_SESSION` when it is set, so from the manager's session a block in the project's session would be `not found`.
- Rex.app takes a session switch from the CLI only with Remote Control on (its Settings, under Rex Server); without it compose asks the app through its AppleScript `show` (macOS), and only when that fails too does `compose crew focus` say the app did not switch.
- pi 1.3 in `--tui-mode regular` (how compose runs implementers) writes OSC 133 prompt marks to the primary screen, and Rex ends a `working` record at the next prompt, so an implementer shows no `working` spinner in Rex; compose follows the turn in pi's session file instead.
- The compactor reads a pane with styling to tell a suggested prompt from typed text; the Herdr app and Rex answer plain text, so there a suggested prompt counts as typed and the compaction waits for the next quiet moment.
- `compose doctor`'s herdr rows (its config, its integrations) are herdr's; the Herdr app and Rex need no settings from compose.
