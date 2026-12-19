# Config reference

`~/.compose/config.json` holds every setting `compose` reads: which models do which job, local model servers, how many agents run at once, and a few naming limits.
This page lists every key, what it means, what it takes, and what happens when it is wrong.
[workspaces.md](workspaces.md) covers the commands around it, and [verify.md](verify.md) covers the per-project `verify.json`.

## The file

- Path: `~/.compose/config.json`.
  Set the `COMPOSE_CONFIG` environment variable to use another file.
- It is created with mode 600.
- It never holds a key.
  Every key lives in `auth.json` (see [Files beside it](#files-beside-it)), and the first command after an upgrade moves any key it finds in `config.json` or `.env`.
- Every command reads it when it starts, so an edit takes effect on the next command.
- A missing file is an empty config, and every key below then has its default.

`compose workspace` edits the `workspace` and `workspaces` keys and the keys in `auth.json`.
Everything else you edit by hand.

## A full example

```json
{
  "workspace": "work",
  "models": {
    "implementer": "pi:openrouter-fast/z-ai/glm-5.3-flash@preset/glm-5-3-flash-fast",
    "fallback": "claude:claude-sonnet-5-5",
    "fallback_after": 2,
    "test_reader": "claude:claude-haiku-5-5",
    "fix": "pi:openrouter-fast/z-ai/glm-5.3-flash@preset/glm-5-3-flash-fast",
    "crew": {
      "planner": {
        "model": "pi:ollama/qwen3-coder:30b",
        "effort": "high",
        "fallback": [
          { "model": "claude:claude-opus-5-5", "effort": "high" }
        ]
      },
      "default": "claude:claude-sonnet-5-5"
    }
  },
  "providers": {
    "ollama": {
      "base_url": "http://localhost:11434/v1",
      "models": ["qwen3-coder:30b"]
    }
  },
  "env": {
    "SOME_VAR": "value"
  },
  "parallel": 20,
  "claude_parallel": 3,
  "branch_prefix": "compose/",
  "max_stack_prs": 10,
  "workspaces": {
    "work": {},
    "lab": {
      "providers": {
        "ollama": {
          "base_url": "http://gpu-box:11434/v1"
        }
      }
    }
  }
}
```

## Where verify and hand tests run

`browser_host`, `verify_host`, `verify_e2e_on` and `local_runs` are set at three levels, and the most specific wins, key by key:

1. the top of `config.json`;
2. the active workspace's entry under `workspaces.<name>`;
3. the project's `.compose/<project>/verify.json`.

A level that leaves a key out leaves the level below in force, and `null` (or `""` for a machine) at a level means none there.
`compose status` prints a `runs` line per project with the machine for each and the level it came from, and `compose doctor` prints the same line and fails on a setting that cannot work (a `verify_e2e_on` of `verify_host` with no `verify_host`, or `local_runs: deny` with something still running here).
`BP_HOST` and `BP_LOCAL_RUNS` in the environment beat every level for `bp`; compose sets both for the teammates and implementers of a project, which is how a project's own choice reaches `bp`.

```json
{
  "browser_host": "reggies-macbook-air",
  "workspaces": { "work": { "verify_host": "build-mini", "local_runs": "deny" } }
}
```

## Keys

| Key | Takes | Default | Means |
|---|---|---|---|
| `workspace` | a workspace name | `default` | The active workspace. |
| `workspaces` | a map of name to settings | none | Per-workspace overrides, see [Workspaces](#workspaces). |
| `browser_host` | a machine name `ssh` accepts: a tailnet name, a host name, or `user@host`; `null` or `""` for none | none (off) | The Mac that shows the browser of `bp launch` without `--headless`, see [Browser host](cli.md#browser-host). Set at the top level, in a workspace, or in a project's `verify.json`, the most specific winning (see [Where verify and hand tests run](#where-verify-and-hand-tests-run)). `compose browser <machine>` writes the top level and `compose browser off` removes it. `BP_HOST` in the environment beats every level, and an empty `BP_HOST` means none. compose passes the project's choice to every teammate and implementer it starts as `BP_HOST`, since they run with a config of their own. Verify's e2e stage uses it only when `verify_e2e_on` is `browser_host`. A relative `bp launch --profile` on the browser host is removed with the session; an absolute or `~/` one stays. |
| `verify_host` | a machine name, as `browser_host`; `null` or `""` for none | none (this Mac) | The machine that runs `compose verify`'s checks and, by default, its e2e stage, see [Verify host](cli.md#verify-host). Same three levels. Needs `tar` and a login shell there, and `compose` for the e2e stage. |
| `verify_e2e_on` | `browser_host`, `verify_host` or `local` | `verify_host` when a `verify_host` is set, else `local` | Where verify's e2e stage runs. `local`: on this Mac, its browser here. `verify_host`: the whole stage (setup, drivers, asserts, the model that drives the page, and the browser) on the verify host. `browser_host`: the stage on the verify host, or on this Mac when there is none, with its browser on the browser host, headed; every case, driver and assert gets `BP_HOST`. When the verify host is also the browser host, its browser is its own. |
| `local_runs` | `allow` or `deny` | `allow` | With `deny`, compose never runs a verify or a hand test on this Mac: no browser, test runner or container. A verify with no `verify_host`, a stage that would run here, or a hand test with no `browser_host` stops and names why; `bp launch` opens nothing here, not even headless. A host that does not answer is waited for (`waiting on <host>`), never replaced by this Mac. Same three levels; `BP_LOCAL_RUNS` in the environment beats them for bp. |
| `models.implementer` | a model id, or `{ "model", "effort" }` | GLM 5.3 Flash on OpenRouter | The model that implements each task, see [Implementer effort](#implementer-effort). |
| `models.fallback` | a model id, `{ "model", "effort" }`, or `null` | `null` | The model a task moves to after `fallback_after` failed attempts. |
| `models.fallback_after` | a whole number | `2` | Failed attempts on the task's own model before the fallback takes over. |
| `models.test_reader` | a `claude:` or `codex:` model id, or `null` | `claude:claude-haiku-5-5` | Reads a failed test run and writes the fix brief. `null` sends the raw output. |
| `models.review` | a `claude:` model id, `{ "model", "effort" }` with a `claude:` id, an OpenRouter model id, or `null` | `claude:claude-opus-5-5` | Reviews the diff in `verify` and `compose review`, confirms each finding, and judges each layer's risk. A `claude:` id runs Claude Code on the subscription, with no tools and none of your customizations. `null` uses the `.env`'s `TEXT_MODEL` through OpenRouter, as does a session of another harness when it is unset. |
| `models.readiness` | a `claude:` model id, or `{ "model", "effort" }` | `claude:claude-opus-5-5`, effort `high` | Judges a technical story (labeled deep-dive on it, its feature or its epic, or one Jev rates technical) in `compose readiness`, after Jev. Runs Claude Code on the subscription, with no tools and none of your customizations. |
| `models.fix` | a model id, or `{ "model", "effort" }` | `claude:claude-opus-5-5` at `high` | The model of verify's fix rounds, every round until the fixers are stuck. A project's `verify.json` `fix_model` beats it. |
| `models.fix_last_resort` | a model id, `{ "model", "effort" }`, or `null` | `claude:claude-fable-5-2` at `medium` | Takes a fix round only once the fixers are stuck: `fix_stuck_minutes` after the first fix round began, or when the fix rounds are spent and verify still fails (one last round). Never the first model to try. `null` turns it off. A project's `verify.json` `fix_last_resort` beats it. |
| `models.crew` | a map of role to entry | none | The model of each teammate role, see [Crew models](#crew-models). |
| `models.tiers` | a map of `cheap`, `standard`, `frontier` to a list of entries | see [Model tiers](#model-tiers-prices-and-the-frontier-budget) | The models of each tier, in order. A tier you leave out keeps its default list. |
| `prices` | a map of model id to 2 or 4 numbers | the built-in list | Dollars per million tokens, see [Model tiers](#model-tiers-prices-and-the-frontier-budget). |
| `harnesses` | a map of harness name to settings | none | Per-harness overrides for a teammate session, see [Harnesses](#harnesses). |
| `providers` | a map of name to server | none | Local OpenAI-compatible servers, see [Providers](#providers). |
| `env` | a map of name to value | none | Environment variables set for the CLI and everything it starts. |
| `parallel` | a whole number of 1 or more | `run` and `resume` use 3, `testcrews` starts all at once | How many agents start at once. |
| `claude_parallel` | a whole number of 1 or more | `3` | The cap on Claude Code sessions among those agents. |
| `fix_stuck_minutes` | a number of 0 or more | `20` | How long after a verify's first fix round began its fixers count as stuck, so the last resort takes the rounds left. A project's `verify.json` `fix_stuck_minutes` beats it. |
| `verify_parallel` | a whole number of 1 or more | `parallel`, else `6` | How many tasks, layers, e2e shards and fixers a verify works on at once. A project's `verify.json` `verify_parallel` and `verify --parallel` beat it. |
| `branch_prefix` | a string | `compose/` | The start of every new project's branch. |
| `max_stack_prs` | a whole number | `10` | The most PRs one stack opens; adjacent layers fold past it. |
| `evidence` | `"linear"` or `"github"` | `"linear"` | Where the `## Evidence` tables are written: the Linear issues, or the stack's GitHub pull requests, which are pushed after every full verify. The evidence rows themselves always stay local, in the project's `results/evidence.jsonl`. A project's `verify.json` `evidence` beats it, see [Evidence on GitHub](verify.md#evidence-on-github). |
| `linear_states` | a map of compose's state to the team's name, or a list of names | none | The team's own names for the Linear states compose works by, see [Linear state names](workspaces.md#linear-state-names). |
| `linear_skip_qa` | `{"label": <name>, "always": [<label names>]}`, both optional | `{"label": "Skip QA", "always": ["Task"]}` | The label for work manual testers skip, and the labels whose issues always take it, see [Skip QA](workspaces.md#skip-qa). |
| `factory.labels` | a label name, or a list of label names | none (off) | Makes the factory build by label: only the unfinished tickets of the repo's Linear project that carry one of these labels, each in its own project, side by side, through to green pull requests, see [The factory builds by label](#the-factory-builds-by-label). |
| `factory.day_tickets` | a whole number of 1 or more | `2` | How many tickets the factory builds at once by day; `compose factory pace <n>` changes it for the running factory. |
| `compact.restart` | a whole number of 0 or more | `120000` | The context size, in tokens, past which the Stop hook replaces a team lead with a fresh one from its handoff instead of compacting it, at the same quiet moment and only when its handoff is current; otherwise it compacts as before. `0` turns it off. The engineering manager is never restarted. The team lead's own auto-compact window is a backstop of 200k, or `compact.ceiling` plus 50k when that is higher. See [herdr.md](herdr.md). |
| `notify.ntfy` | an `http://` or `https://` topic URL | none (off) | Sends a phone notification for a gate only you can clear, see [Phone notifications](#phone-notifications). |
| `fleet.background` | `"auto"`, `true` or `false` | `"auto"` | Whether agents run in the background, with no pane drawn: `"auto"` turns it on in the Herdr app and Rex, see [Background agents](#background-agents). |
| `fleet.foreground` | a list of role names | `["orchestrator"]` | The roles that always get a pane: teammate roles, `implementer`, or `verify`. |
| `push_stack` | `true` or `false` | `false` | The standing go to push a verified stack (`compose stack --submit`) without asking, see [Standing permissions](#standing-permissions-and-review-policy). Also a verify.json key. |
| `force_push_stack` | `true` or `false` | `false` | The standing go to force-push the project's own stack branches (`--update`, rebases, fix rounds) with a lease; never another branch. Also a verify.json key. |
| `pr_ready` | `true` or `false` | `true` | Whether compose opens its PRs ready for review. `false` opens them as drafts. Also a verify.json key. |
| `submit_after_verify` | `true` or `false` | `false` | A full `verify` that passes pushes the stack itself. Also a verify.json key. |
| `land` | `"off"`, `"low"` or `"low,medium"` | `"off"` | The risk levels `compose land --policy` merges once checks pass and every review thread is resolved. Also a verify.json key. |
| `max_open_stacks` | a whole number of 1 or more, or `null` | `null` (no limit) | The factory starts no new feature while this many stacks are submitted and not merged. |

A command's own flag always wins over the config.
`--parallel N` beats `parallel`, and `crew start --model` beats `models.crew`.

## Model ids

A model id names the harness that runs it.

| Id | Runs in | Used by |
|---|---|---|
| `pi:<provider/model>` | pi | implementers, fallbacks, fix rounds, teammates |
| `pi:<local provider>/<model>` | pi, on a local server | the same, see [Providers](#providers) |
| `claude:<model-id>` | Claude Code with that model | implementers, `test_reader`, teammates |
| `claude` | Claude Code with its default model | implementers, teammates |
| `codex:<model>` | Codex with that model | implementers, `test_reader`, teammates |
| `codex` | Codex with its default model | implementers, teammates |
| `<local provider>/<model>` | OpenCode, on a local server | implementers, fallbacks, fix rounds |
| anything else | OpenCode | implementers, fallbacks, fix rounds |

- `test_reader` takes a `claude:` or `codex:` id and runs headless with read-only tools.
- Teammate sessions (`models.crew`) run in Claude Code, pi or a harness from [harnesses.md](harnesses.md), so an OpenCode id there stops `crew start` with a line saying so.
- `run` and `resume` send every model they may call one tiny prompt before they clone anything.
  A wrong id or preset stops the run there with the provider's message.
- Crew models are probed when a teammate starts, and a good answer is cached for a day in `model-probe.json`.
  `compose models --probe` clears the cache and asks again.

## Models and the fallback

- `fallback_after` counts misses, errors and timeouts.
  A task stays on `implementer` until it has that many failed attempts, then moves to `fallback` in a fresh session that carries the failure.
- A rate limit, or a provider too busy to start the turn (a 429 or a 5xx before any token), moves the task at once.
  With no fallback it gets a fresh session after a wait and the attempt is not counted.
- `bench` never falls back.
- `fix` is read once at startup and set as `COMPOSE_FIX_MODEL`.

## Implementer effort

`models.implementer`, `models.fallback` and `models.fix` each take a model id, or `{"model": ..., "effort": ...}` as a crew entry does.

```json
"models": { "implementer": { "model": "claude:claude-sonnet-5-5", "effort": "high" } }
```

- Every implementer turn on that model runs at that effort, whichever task, fallback or fix round it is.
- Each harness gets it in its own flag:

| Harness | Flag | Levels |
|---|---|---|
| Claude Code | `--effort` | `low`, `medium`, `high`, `xhigh`, `max` |
| pi | `--thinking` | `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` |
| Codex | `model_reasoning_effort` | `none`, `minimal`, `low`, `medium`, `high`, `xhigh` |
| OpenCode | `--variant` | the provider's own variant names |

- A level the harness does not take stops every command at startup, naming the setting.
- With no effort, pi runs at `low` thinking and every other harness at its own default.
- A task that starts on a tier's model (see [Model tiers](#model-tiers-prices-and-the-frontier-budget)) runs at that tier entry's effort, unless `implementer`, `fallback` or `fix` names the same model with one of its own.

## Crew models

`models.crew` picks each teammate's model by role.

- An entry is a model id, or `{"model": ..., "effort": "high", "fallback": ...}`.
- `effort` sets Claude Code's `--effort`, or pi's `--thinking` for a `pi:` model.
- `fallback` is one entry or an ordered list.
  `crew start` probes the model, then each fallback in turn, and takes the first that answers.
  When none answers it stops before opening a tab and names each model with its error.
- Two names are not roles: `default` is used by any role with no entry, and `small` is a name to pass to `crew start --model small`.
- A role is looked up in this order: its own entry, then the entry named by its first word (`design-003` finds `design`), then a built-in default (the designer and the hand test's QA, `handtest-qa`, are Opus 5.5 at high effort), then `planner` for the architect, then `default`, then bare `claude`.
- The team lead is `orchestrator`, else `default`.
  It delegates, so it never uses `planner`.

## Model tiers, prices and the frontier budget

Every model belongs to one of three tiers: `cheap`, `standard` and `frontier`.
Each role starts on the highest tier it may use: `small` and `test_reader` on cheap, `explore`, `research`, `perf`, `toolsmith`, `groundwork`, `orchestrator`, the implementer and the code-writing `tests` and `fix` roles on standard, and `planner`, `architect`, `designer`, `designer-plan` and `handtest-qa` on frontier.
An implementer with no `model:` of its own starts on cheap, or on standard when its route's depth is `DEEP`.
A cheap model that fails `fallback_after` attempts moves to the first standard model.
`compose tier` pins a tier for a story or the whole project, and a task's `tier:` key pins one task ([cli.md](cli.md), [tasks.md](tasks.md#model-tier)).

`models.tiers` replaces the list of a tier, and an entry is a model id or `{"model": ..., "effort": "high"}` as in [Crew models](#crew-models).
The first entry of a tier is the model its implementers use, and a teammate whose `models.crew` chain holds models above its tier drops them.
A teammate that starts on a lower model than its entry keeps the entry's effort, and `crew start` and the teammate's record name the tier and what lowered it (the role's ceiling, or a tier pin or the frontier budget).
A role name with a number after its name, such as `groundwork2` or `groundwork-2`, takes the entry and ceiling of `groundwork`.
The default lists are:

| Tier | Models |
|---|---|
| `cheap` | `claude:claude-haiku-5-5`, `pi:openrouter-fast/z-ai/glm-5.3-flash@preset/glm-5-3-flash-fast` |
| `standard` | `claude:claude-sonnet-5-5` |
| `frontier` | `claude:claude-opus-5-5`, `claude:claude-fable-5-1`, `pi:openai/gpt-6-astra`, each at high effort |

```json
"models": { "tiers": { "frontier": [{ "model": "claude:claude-opus-5-5", "effort": "high" }] } }
```

A Codex session with no `harnesses.codex` block also puts every entry of these lists on a `claude` or `claude:<id>` model on bare `codex`, with its effort kept, and a `codex` block still replaces that default whole, see [harnesses.md](<harnesses.md>).

`prices` gives the list price of a model in dollars per million tokens: two numbers (input, output) or four (input, output, cache write, cache read).
Your entries are added to the built-in ones and win over them.
`compose status` and `compose cost` use them for the spend of each tier and of each teammate, as reference dollars at list prices for a Claude Code call and as real dollars for any other model.
A model with no price shows `+?` beside its tier and `?` beside its teammate.
A model that is on no tier, such as `claude:claude-fable-5-2` with the default tiers, is shown in an `other` row of the tier spend, and it is not counted against the frontier limit.

```json
"prices": { "pi:ollama/qwen3-coder:30b": [0, 0], "claude:claude-opus-5-5": [4, 20, 5, 0.2] }
```

The frontier spend of a project is held to a limit, 25 dollars unless `compose budget --project <slug> frontier <dollars>` sets another.
The limit lives in the project's `results/budget.json` as `{"frontier": 25}`.
A project that has spent the limit starts new frontier work on standard and reports `needs-user` to the team lead, until the limit is raised.
A file that is not an object, or a `frontier` that is negative or not a number, stops the command with a line that names the file.

## Harnesses

A harness is the program that runs a model, and [harnesses.md](harnesses.md) lists them.
A `harnesses.<name>` block is merged over the workspace's settings one level deep for a session of that harness.
Each block needs `models.crew.default`.
Claude Code needs no block, and Codex has a built-in one that a `codex` block replaces, see [harnesses.md](<harnesses.md>).
The `harnesses` key itself is gone from the merged settings.

```json
{
  "models": {
    "crew": { "default": "claude:claude-sonnet-5-5" }
  },
  "harnesses": {
    "codex": {
      "models": {
        "crew": { "default": "codex" }
      }
    }
  }
}
```

A Codex session reads its crew models from the `codex` block, else from the default made from the top level, which puts every Claude model on bare `codex`, and every other key from the workspace.

## Providers

`providers` declares OpenAI-compatible servers, such as Ollama, LM Studio, or vLLM, that can run a model for free.

```json
"providers": {"ollama": {"base_url": "http://localhost:11434/v1", "models": ["qwen3-coder:30b"]}}
```

| Field | Takes | Means |
|---|---|---|
| (the map key) | lowercase letters, digits, `-` and `_`, starting with a letter or digit | The provider's name. `openrouter`, `openrouter-fast`, `codex`, `gemini` and `grok` are reserved. |
| `base_url` | a URL starting with `http://` or `https://` | Required. The server's OpenAI API root, such as `http://localhost:11434/v1`. |
| `models` | a list of model ids | Optional. When set, a model of this provider that is not in the list stops every command. When unset, any id is accepted. |

Using one:

- `pi:<provider>/<model>` runs the model in pi.
  `compose` writes `~/.compose/pi-providers.js` from this map and gives it to every pi it starts, and rewrites it when the map changes.
  pi's own `models.json` is never touched.
- A bare `<provider>/<model>` runs it in OpenCode.
- Any model setting can name one: `models.implementer`, `fallback`, `fix`, and every `models.crew` entry (those must use the `pi:` form).
  `test_reader` cannot, since it takes a `claude:` or `codex:` id.
- Claude Code never runs a local model.
- A local call costs `$0.0000` and shows up in the cost line as a row under the provider's name, with its calls and tokens.

A server that needs a key gets one per workspace:

```bash
pbpaste | compose workspace key work --provider ollama
```

The provider must be declared first.
The key goes into `auth.json`, and `compose` hands it to the harness as `<NAME>_API_KEY` (the name in capitals, every other character as `_`, so `lm-studio` gives `LM_STUDIO_API_KEY`).
A workspace with no key of its own for a provider uses `default`'s.
A server with no key needs no command, and nothing is sent in an `Authorization` header.

Before any probe or run, each local provider the command will call must answer `GET <base_url>/models` within 5 seconds.
Any HTTP answer counts, even an error status, since it shows the server is up.
When it does not answer, nothing is probed, cloned or run, and the line says:

```text
local provider ollama at http://localhost:11434/v1 is not answering: start the server, then run again
```

`compose doctor` shows one row per declared provider.

## Workspaces

A workspace is one set of keys plus optional overrides.
`default` is the top level of the file itself, so it always exists and is active when `workspace` is unset.
A name under `workspaces` holds the same keys as the top level, and the active one is merged over the top level one level deep:

- For a plain value (`parallel`, `claude_parallel`, `verify_parallel`, `branch_prefix`, `max_stack_prs`), the workspace's value replaces the top-level one.
- For `models`, `env`, `providers`, `notify`, `factory`, `linear_states` and `linear_skip_qa`, the workspace's entries replace the top-level entries of the same name, and the top-level entries it does not name stay.
- That is one level only.
  A workspace's `models.crew` replaces the whole top-level `models.crew`, and a workspace's `providers.ollama` replaces the whole top-level `providers.ollama`, so give it its own `base_url` and `models`.

A `workspace` naming an entry that is not under `workspaces` stops every command.
The key commands, the names and the billing rules are in [workspaces.md](workspaces.md).

## Standing permissions and review policy

`push_stack`, `force_push_stack`, `pr_ready`, `submit_after_verify`, `land` and `max_open_stacks` are the product owner's standing go.
Each can be set at three levels, and the most specific one that names the key wins:

1. The project: `.compose/<project>/verify.json`.
2. The active workspace: `workspaces.<name>` in `~/.compose/config.json`.
3. The top level of `~/.compose/config.json`.

A setting counts as the same go as the product owner's `CLAUDE.md`, and compose reads it from those files on every action, never from memory, so a compaction or a new session cannot lose it.
The engineering manager and the team lead do not ask for what a setting allows.
`compose status` lists every policy that is set with the level it came from, and so does the `event standing_policies` line of `watch --now`.
A value in the config that is not one of the key's is refused when any command starts, naming the key.
A bad value in a project's verify.json counts as the key's default, never as the next level's, so a typo never pushes.

- `push_stack` makes a full `verify` that passes submit the stack with a plain push, as `submit_after_verify` does.
  An explicit `submit_after_verify: false` keeps the stack local.
- `force_push_stack` also pushes changed layers with `--update` (`--force-with-lease` on the PR head).
  It never covers `--overwrite`, a base ahead of its remote, a branch that is not the project's own, or a merge outside `land`.
  The older verify.json key `force_push` reads as `force_push_stack`.
- `pr_ready` is on unless it is `false`, because compose has always opened ready PRs (`gh stack submit --open`); `false` opens drafts and leaves the ready sweep off.
- `land: low` merges a stack with `compose land --policy`: every open PR's checks pass (its required checks, or all of them when none is required), every review thread is resolved, and its `## Risk Assessment` says low.
  `low,medium` also merges medium.
  A stack with no risk judgment, or a level the policy does not name, waits for the product owner's go.
  `compose stack --submit` starts `compose land --policy --wait` for a project whose `land` is not off; it looks every minute for up to 72 hours, lands the stack and reports `LANDED by the standing land policy` to the team lead.
  Without `--wait` the command looks once.
- `max_open_stacks` counts the repo's projects with a stack on GitHub that is not merged or closed.
  At the limit the factory dispatches nothing new and says `event factory=held`; this reads the workspace and top level only, as a new feature has no project yet.

The rest of the never-set stays: money, deletes, merging to main outside the `land` policy, and anything not named here.

## The factory builds by label

`factory.labels` turns the factory into a queue of labeled tickets.
It is read from the active workspace, so each workspace has its own labels, and a workspace without the key keeps the factory on the product delivery plan.

```json
{
  "workspaces": {
    "work": { "factory": { "labels": ["bug", "qa finds"], "day_tickets": 4 } }
  }
}
```

- A label name matches in any letter case, and one name may be written without the list: `"labels": "bug"`.
- Each turn the factory reads the repo's Linear project and starts every ticket in Todo, Backlog or Planning that carries one of the labels, oldest first by issue number.
- `factory.order` sets that order: `"oldest"` (the default) or `"newest"`, which starts the newest tickets first.
- Every ticket is its own project, with its own worktree, team lead and stack, so tickets build side by side.
  `factory.day_tickets` caps how many build at once (`night_tickets` at night), and a verified ticket gives its place up.
- Its team lead plans it, builds it, verifies it, opens its pull requests ready for review, fixes what an AI reviewer found when the finding is valid (every valid thread of the stack in one pass, with no planner when the fixes together are a small fix of at most 30 lines, then one push), answers it when it is not, and reports done when every pull request is green.
  It never merges.
- The label is your standing go for that ticket: to build it, to push its stack, to force-push its changed layers with a lease, and to mark its pull requests ready.
- The PRD, the product delivery plan, the readiness judge and the planning offers are not used in this mode.
- A running factory reads the config when it starts: after a change, run `compose factory stop` and `compose factory start`.

The team lead's steps are in `sections/0t.md`.

## Env

`env` is a map of variable names to values.
Each is set in the CLI's environment, so pi, OpenCode, Claude Code and the tools they start inherit it.
Values are turned into strings.
A name ending in `_API_KEY` is treated as a secret and kept out of logs, but keys still belong in `auth.json`, not here.

## Parallel limits

- `parallel` is how many agents start at once.
  `run` and `resume` use the flag, else this, else 3 (`resume` falls back to the halted run's value).
  `testcrews` starts every writer at once when it is unset.
  `designcrews` never reads it, since Figma's write rate limit caps its builders.
- `claude_parallel` is a second cap for Claude Code sessions only, because parallel Claude writers slow a machine more than the same number of pi calls.
  pi and OpenCode tasks do not count against it.
  A task that only falls back to Claude mid-run is not counted either.
- `verify_parallel` is how wide a verify works: the tasks it judges, the layers it checks, the e2e shards it runs and the fixers it starts at once ([verify.md](verify.md#side-by-side)).
  `verify --parallel` wins, then `verify_parallel` in the project's `verify.json`, then this, then `parallel`, then 6.
  Fixers that run in Claude Code also stop at `claude_parallel`, and e2e shards stop at 4 unless `verify.json` sets `e2e_parallel`.
  `compose stack --submit` checks its layers at the same width.
- A value that is not a whole number of 1 or more stops every command.

## Load marks

`load` sets the machine's load marks: `warn`, `high` and `low`, as 1-minute load averages.
Without them they are 1.25, 1.5 and 1.0 times the cores.
Above `warn` compose tells you; above `high` it holds new starts and pauses teammate sessions, and the hold ends below `low`.
Every compose process reads the marks from the config file itself each time it judges the load, so an edit reaches watches and runs that are already going, `rewake` and `timed` included.
A config with no `load` block (the scratch config of code compose starts, or a workspace's own) reads the marks in `~/.compose/config.json`, so no two processes judge the shared hold by different marks and flip it.
The hold in `~/.compose/load.json` is shared, and it ends below the `low` in the config now, whoever began it.
A value that is not a number above 0 stops every command, and so does a `low` that is not below `high`, a mark you leave out counting as its default (a `low` of 150 alone on 16 cores means a `high` of 24, and is refused).
`compose timed <seconds>` runs a one-file or name-filter test run at once, and a whole suite waits for a hold to end for at most those seconds before it exits 124 without starting.
Load shedding never pauses the tree it runs in, nor a tree that holds a `compose verify` or a `compose crew start` waiting at the gate (stopped, that start could never see the gate open), nor a teammate whose pane shows a turn in progress (a stopped session cannot answer its API connection, and comes back asking for a resend).
It asks the host about those teammates once a minute, and resumes one paused session every 10 seconds once the load is below `low`.
macOS memory pressure (level 2 or more) holds and pauses too, whatever the load, until it clears.
A paused session keeps its memory, so while any is paused for it the watch tells the manager, and the desktop, every 10 minutes: how many are stopped and the largest process compose did not start.
A resumed session, a load warning and its end, and the end of a hold (`event load=released`) never wake a watch on their own: they come with the next wake, the resumed ones as one line.

## Branch names and stack size

- `branch_prefix` starts every new project's branch.
  `init` reads it once and stores the full branch in the project's `verify.json`, so changing it later affects new projects only.
  An empty string names branches after the slug alone.
  Task, test and layer branches are that branch plus `-NNN`, `-tests-NNN` and `-layer-NN`.
- `max_stack_prs` caps the PRs one stack opens.
  The same key in a project's `verify.json` overrides it.

## Background agents

A project can run 50 agents at once, and a terminal host that draws every one of them keeps the machine's window server busy for no one.
With `fleet.background` on, only the agents you talk to get a pane: the engineering manager (your own session) and the roles in `fleet.foreground`, the team lead by default.
Every other teammate, every implementer, and the verify follower run with nothing drawn:

```json
{"fleet": {"background": "auto", "foreground": ["orchestrator"]}}
```

`"auto"` is on in the Herdr app and Rex, and off in herdr.
In the Herdr app a background agent is a terminal herdr-core runs with no pane, still named, so `compose crew prompt`, `crew read` and `crew keys` reach it as before.
The compose panel lists it with its Linear issue, and `compose crew focus` gives it a tab when you want to watch it or answer it ([hosts.md](hosts.md#background-agents)).
In Rex a background agent is a detached block: it runs in the project's session in no window, and `compose crew focus` places it in a window of its own.
herdr draws every agent it holds, so there `true` only takes the implementers out of their tab: each turn then runs as a headless pi, which the team lead cannot steer mid-turn.
`false` gives every agent a pane, as before.

## Phone notifications

`notify` is off unless the file has it, and nothing turns it on for you:

```json
{"notify": {"ntfy": "https://ntfy.sh/<your-topic>"}}
```

With it, compose posts one line to that [ntfy](https://ntfy.sh) topic when a gate stops that only you can clear:

- A billing halt (the line says to top up, then `compose resume`).
- An agent blocked on a prompt only you can answer, such as a sign-in or an allow.
- A verified stack waiting for your push approval, while away or yolo is on with push off and the project's `submit_after_verify` is not on ([verify.md](verify.md#config)).
- A teammate's `needs-user` or `blocked` report that asks for a sign-in, a payment, an approval or a push, while away or yolo is on.

The message is the project slug as the title and a fixed one-line summary, so it holds no key, no code and no free text from a report.
It goes by `urllib` with a 10 second limit, and a topic that does not answer never stops a run.
A value that is not an `http://` or `https://` URL turns it off.
In a workspace, `notify` merges one level like `models`, so the workspace's `ntfy` replaces the top-level one.
Anyone who knows the topic name can read it, so pick a long random one.

## Files beside it

All of these live in `~/.compose/` (the folder of `config.json`).

| File | Holds | Edit it? |
|---|---|---|
| `config.json` | This page. | Yes. |
| `auth.json` | Every key, at mode 600 in a directory of mode 700: `{"workspaces": {"<name>": {"openrouter": ..., "linear": ..., "provider:<name>": ...}}}`. | Through `compose workspace key`, never by hand. |
| `.env` | `TEXT_MODEL*` settings for the fast model (the review when `models.review` is unset) and jev's text helper, and `JEV_MODEL` for Jev (`jev-latest` by default). The process environment wins over it. | Yes, for those settings. |
| `model-probe.json` | The day's cached crew model probes, and the ten-minute pass of the Figma sign-in check a design role's start makes. | No. `compose models --probe` clears it. |
| `pi-providers.js` | The pi extension generated from `providers`. | No. It is rewritten when `providers` changes. |
| `<name>.key` | A 0600 key file for OpenCode: `openrouter.key`, or `<provider>.key` for a keyed local provider. | No. `compose` writes it. |

## When the config is wrong

A bad entry stops the command with one line that names the entry.

| Line | Fix |
|---|---|
| `active workspace '<name>' is not under "workspaces"` | Add the workspace, or set `workspace` to one that exists. |
| `provider names are lowercase letters, digits, - and _: '<name>'` | Rename the provider. |
| `providers.<name> is reserved: openrouter models already route there` | Pick another name. |
| `providers.<name> needs a base_url such as http://localhost:11434/v1` | Give it a `base_url` that starts with `http://` or `https://`. |
| `providers.<name>.models must be a list of model ids` | Make `models` a list of strings, or remove it. |
| `<model> is not in providers.<name>.models: <the list>` | Add the model to the list, or use one that is in it. |
| `parallel must be a whole number of 1 or more` | Same for `claude_parallel` and `verify_parallel`. |
| `linear_states.<name>: compose has no such state` | Use one of Backlog, Todo, Planning, In Progress, In Review, Done as the key. |
| `linear_states.<name> must be the team's name for <state>, or a list of names` | Give the state a name, or a list of names with the one compose writes first. |
| `linear_states.<name>: '<team name>' already stands for <state>` | A team's state is one of compose's states, not two: remove it from one entry. |
| `models.tiers.<tier>: tiers are cheap, standard, frontier` | Rename the tier. |
| `prices must be an object of model id to 2 or 4 numbers, not <value>` | Make `prices` a map of model id to a list of 2 or 4 numbers. |
| `prices.<model> must be 2 or 4 numbers` | Give that model 2 numbers (input, output) or 4 (input, output, cache write, cache read). |
| `providers.<name> is reserved: codex, gemini, grok name harnesses, not providers` | Pick another name. |
| `no "harnesses.<name>" block` | Add the block for that harness, which only `gemini` and `grok` need today, see [Harnesses](<#harnesses>). |
| `harnesses.<name>.models.crew has no "default"` | Add `models.crew.default` to the block. |
| `... teammate sessions run in Claude Code, pi, ...: use ...; OpenCode ids are for implementers only` | Use an id of a harness the line names under `models.crew`. |

## Checking it

- `compose workspace` lists the workspaces and shows the active models.
- `compose doctor` checks the keys by presence only and shows one row per local provider.
- `compose models --probe` clears the cached probes and asks every crew model again.
- `compose run` and `compose verify` print `workspace <name>` first, so check it before spending.
