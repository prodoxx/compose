---
title: "The Linear MCP is denied by the guard hook, because the rule in the skill text did not hold"
author: Reggie
date: 2026-12-06
branch: worktree-agent-a45ed2d92f933f35c
cost: { minutes: 60, tokens: 600000 }
id: l-5b1f3c9e
scope: repo
status: active
src: agent
touches:
  - bin/fc_hooks.py
  - bin/fc_linearws.py
  - bin/fc_linearapi.py
  - bin/fc_linear_cmd.py
  - bin/fc_repolist.py
  - hooks/hooks.json
---

## Decided
- Three of four kinds of session already could not reach the Linear MCP: a teammate's `crew start` denies it with `--disallowedTools`.
  The engineering manager, a plain Claude Code session in a compose repo, and their subagents could, and used it about 500 times in 30 days, though SKILL.md and the crew brief said never.
  Text did not hold, so `compose guard` (the PreToolUse hook) now denies every tool of a server with `linear` in its name, naming the `compose linear` command that does the same.
- The deny condition is one thing: the active workspace has a Linear key (its own, else default's), read straight from config.json and auth.json.
  It is not per repo or per role, because the key and the active workspace are machine-wide, and a hook cannot ask which repo "compose serves".
  With no key it allows the tool, so a machine without compose keeps its connector.
- `COMPOSE_ALLOW_LINEAR_MCP=1` in a session's environment allows it.
  Only the product owner can set it (the hook reads Claude Code's own environment), and it is there because a tool with no verb (milestones, initiatives, diffs) would otherwise be a dead end.
- The hook reads the files itself and never calls apply_config: apply_config moves old keys, exits on a bad config, and prints, none of which a hook may do.
  An unreadable config or auth file allows the tool.
- The verbs the MCP served and `compose linear` lacked went into a new module, fc_linearws (whoami, users, teams, states, projects, attachments, download, assign, delete-comment, doc search), because fc_linear_cmd.py and fc_linear.py are at the 600 line cap.
  fc_repolist.cmd_linear routes to it, since a lower module cannot import it.
- `download` sends the key only to https://uploads.linear.app and follows a redirect by hand without the key: urllib's own redirect handler would forward the Authorization header to wherever Linear points.
  It saves under the url's name with an extension from the content type, so the Read tool shows an image.
- `get --comments` now prints each comment's id on its header line, since `delete-comment` takes it.

## Tried and ruled out
- Denying only by cwd (a repo with `.compose/linear.json`): it would leave the engineering manager's session in a parent folder, and a repo not yet linked, using the MCP.
- Equivalents for every MCP tool: milestones, initiatives, cycles, diffs, releases, templates and the like have none and fall to the generic deny; no session used them in the 30 days measured.
- Editing a comment (save_comment with an id): delete-comment and comment again does the same, so no `comment --edit`.

## Watch out
- The matcher in hooks/hooks.json is `mcp__.*[Ll]inear.*`; the decision itself reads the server name, so a tool named linear_x on another server is not denied.
- A new MCP tool name that `compose linear` gains a verb for goes in fc_hooks.LINEAR_USE; test_linear_mcp checks every verb a reason names exists.
