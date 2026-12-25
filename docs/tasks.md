# Task issues

Each task is a Linear issue with a brief the implementer follows and a block the CLI reads.
This page shows that format and what `sync` does with it.

A task is a Linear issue under the project's feature, directly or under a story.
Its title is the task's title.
Its description is the implementer's brief and ends with the block the CLI reads.
A complete description looks like this:

````markdown
## Goal
One paragraph. What to build, where, exact export names.

## Acceptance criteria
- One bullet per behavior.

## Test plan
- How to run: the `test:` command below.
- Covered: which behaviors the test exercises, in words.
- Holdout: for a protected test, state that it has cases not listed here.

## Constraints
- The plan's Global constraints that apply here. No new dependencies beyond what the goal names. Do not edit protected files.

## Interfaces
- Consumes: `parseNode(node: Node): Entry` from extension/parse.js (task 001)
- Produces: `snapshot(page: Page): Entry[]`, exported from extension/snapshot.js

```compose
id: 002
repo: acme/extension
files: extension/snapshot.js, tests/snapshot.test.js
test: node --test tests/snapshot.test.js
```
````

`compose route` labels each criterion, and `compose tasks` prints the labels:

- `test`: important logic that can break without anyone seeing it (a branch, a loop, a parser, money, security).
  The implementer writes one small test for it, so the task names the unit's test file in `files:` and runs it in `test:`.
  `run` does not pass the task until that file has changed, with or without a `scenarios` block.
  A `fix-then-regression-test` task (a Bug label) is the exception: its regression test, written after the fix and proven against the old and the new code, is the test, so the implementer owes no other.
- `check`: everything else.
  The repo's existing checks are the proof, so the task owns no new test file, and `test:` is the cheapest existing check that shows the work exists.
  A test file that is already at the base may be in its `files:`: a rename, a delete or reworded copy has to update the test that pins it.

`sync` needs an `id:` and a `test:` in the block, so a new task starts with an existing check, and its test file is added once `route` has labelled a criterion `test`.
An edited brief is labelled again, so run `route` once more before `spec-check`.
`spec-check` fails a task with no `test` criterion that owns a test file the base does not have yet or whose `test:` starts with `grep -q` on one, and a task with a `test` criterion whose `test:` names no file it lists.
It leaves a task with a `protected:` test, and one with no labels, to the rules below.

`## Interfaces` names, with exact signatures, what the task takes from other tasks (Consumes) and what other tasks take from it (Produces); a task nothing crosses omits it.

The `## Test plan` may end with an optional `scenarios` fence, one scenario per criterion labelled `test` (every criterion, for a protected test or a task with no labels):

````markdown
```scenarios
id: 1
scenario: A snapshot of an empty page is empty
given: a page with no nodes
when: snapshot runs
then: it returns an empty list
negative_cases: a null page
test_type: unit
oracle: the returned list
```
````

- A line `id: <n>` starts a scenario, and the ids are the numbers of those criteria, in order.
- The keys are `id`, `scenario`, `given`, `when`, `then`, `test_type` and `oracle`, all required, and `negative_cases`, optional.
  A key is lowercase letters and `_`, and a line that is not `key: value` joins the previous value after one space.
- The implementer writes a case per scenario in the task's test file.
- A protected test's writer writes a case per scenario and per negative case, then adds holdout cases none of them lists.
  The regression writer's brief carries the block too.
- `spec-check` fails a task whose scenario lacks a required key, whose ids do not match those criteria, or that has a line shaped like a key with a capital or a digit (`Given:`, `step2:`), which would join the value above it.
  A task without the block is read exactly as before.

More rules apply to the block and the issue around it:

- The `covers:` field names the story's acceptance criteria the task builds by their AC numbers (`covers: AC1, AC3`).
  A criterion's number is its `AC<n>` label, else its place under `## Acceptance criteria`.
  Where a story labels its criteria `AC<n>`, only the labelled items count.
  A checkbox (`- [ ]`, `- [x]`) and a dated change note (`* 2026-12-10 Name (QA): ...`) are never criteria, and a plain label line (`User flow`, `**Change notes**`) after a blank line ends the criterion above it instead of joining its text.
  `spec-check` fails a story with a criterion no task names, and a task that names a criterion its story lacks.
  `compose tasks` prints each story's criteria with the tasks that name them, and warns of a criterion with none.
  The roll-up keeps a story In Progress, and names the criterion, while one has no task.
  It also keeps the story In Progress while verify's story acceptance did not prove a criterion that has a task ([verify.md](verify.md#stages)).
  A story whose tasks name no criteria at all (made before the key) is not held by `run`, `tasks` or the roll-up, and fails `spec-check` with the line to add.
- The `after` field comes from the issue's "blocked by" links to other tasks of the feature in the same repo.
  Each linked task becomes the layer this task stacks on.
- The `repo:` field, on the line after `id:`, is the `<owner>/<name>` of the repo that builds the task, one of the project's `## Repos`.
  The first `compose linear project`, `spec-check` or `planner` from a checkout writes it on the project's open tasks that have none when this repo is then the only one listed, and names each ticket it wrote; it writes none when an open task already names another repo, and when the list holds other repos too it writes none and names the open tasks that have none.
  A planner writes it on each new task.
  `spec-check` fails a task with no `repo:`, with one the project's list lacks, or with one that is not on this machine; a Done task is never checked for it.
  Once any task of the feature names a repo, or the project's list held more than one repo when this checkout last read it, `sync` holds a task with no `repo:` that is not Done: it waits on `its repo (no repo: on the task)`, and `run` never starts it in a guessed repo.
  A "blocked by" link to a task of another repo never stacks: `run` holds the task until that task is Done or Canceled, and says `<linear id> is a task of <repo>: it holds until it is finished there`.
- Any other "blocked by" link (a design story, another feature's issue) does not stack.
  `run` holds the task until that blocker is Done or Canceled, or In Review with the Design label, as of the last `sync`.
  A blocker in any other state is let go when git shows its code in the trunk the run starts on: the task branch of the blocker, or the top layer of the project that builds it once all its tasks passed, is an ancestor of that trunk.
  `run` prints the unblocked ids with that proof in its first lines, and the blockers still held with the reason.
- The `model:` field picks another implementer for one task.
  Leave it unset unless the product owner decided otherwise.
- The `reads:` field lists files the implementer may read, read-only, beyond its own `files:`, the `protected:` test and what trail ask finds.
  Use it when the task calls a module's values or types (`reads: src/keywords.ts`) or ports data from an older commit (`reads: 940bd04:src/cases.ts`, the file as `git show 940bd04:src/cases.ts` prints it).
  A `<commit>:<path>` entry is written into the clone as `.reads/<commit>/<path>`, kept out of git, and the prompt names where.
  The implementer reads nothing else, so a fact that lives in another file or an older commit belongs here, not in the brief, which stays under 2500 characters.
  `spec-check` fails an entry that is absolute, has `..` or a glob; `run` says on its log line when an entry names no file or no revision.
- A task that removes or replaces tests has no test to write, so it leaves `protected:` empty.
  It lists the files it removes under `delete:` (and the replacement test under `files:`, which needs a criterion labelled `test`), and its `test:` is the command that proves the result.
  `run` removes the `delete:` paths even when `test:` passes before the change, so the task never ends `already_green` with nothing removed.
- `protected:` names a test a verification policy's globs or the product owner ask for; every other task leaves it out.
  A code task with no `protected:` test fails `spec-check` while it has no labels or a policy forces it to `test-first`, unless `route: check-only` is pinned (`compose quick` pins it; the planner does not).
- Only an issue with the block counts as a task.
  Stories, for example, have none.

## Model tier

The optional `tier:` line pins one task to `cheap`, `standard`, `frontier` or `no-frontier`.
It beats the pin of the task's story and of the project (`compose tier`).
It picks the model of an implementer only while the block has no `model:` line, because `model:` names the model itself.
Any other value stops the task from loading with `<id>: tier must be cheap, standard, frontier or no-frontier, not <value>`.

```compose
id: 003
files: src/cart.js
test: node --test tests/cart.test.js
tier: standard
```

## Design tasks

A design task is the same issue with `kind: design` and a `nodes:` line in place of the `files:` line.
The `nodes:` line lists the page and frames the builder draws, like `Checkout/Cart, Checkout/Pay`.
The optional `figma:` line is a file key or url for a task whose file is not the project's stored one.
The `test:` command is `compose figma judge --project <slug> --only NNN`.

````markdown
```compose
id: 006
kind: design
nodes: Checkout/Cart, Checkout/Pay
figma: AbCdEf123456
test: compose figma judge --project my-feature --only 006
```
````

Three rules apply to design tasks.
Two design tasks never share a page.
A design task never runs, stacks, or is judged from files.
The builder saves the node tree as text and screens of its nodes under `results/`, and the judge reads both.
So a criterion may name what a screen shows (no label cut off, the total aligned with the prices) as well as exact values the tree holds (a token, a component key).

## Code tasks that build a Figma node

A code task names the Figma nodes it builds on a `figma_nodes:` line, like `figma_nodes: 7-21, 9-144`, and its brief never carries their JSON.
`run` fetches each node through Framelink as the task starts, from the `figma:` file or the project's stored one.
It writes them into the task's clone as `.figma/<node>.json`, kept out of git, and the implementer may read them.
It keeps the same JSON in the project, in `results/figma/nodes/<file key>-<node>.json`, and verify holds the build to it.
Verify's design stage compares the task's code with each node, element by element, and a confirmed mismatch fails verify ([verify](verify.md#stages)).
An e2e case whose `assert` is `compose figma match --project <slug> --only <id>` measures the rendered page against the node as well ([verify](verify.md#measuring-a-build-against-its-figma-node)).
So one acceptance criterion of the task states the node's look with values measured on it: the wrapper's fill as a hex, its border, radius or padding in px, and the variant of each component it places.
`compose spec-check` fails an open task with `figma_nodes:` whose criteria hold no hex colour and no px value: criteria of words alone ("shows 'Upload your resume'") are met by a bare element.
A task's file is its own `figma:` line or the project's stored file, and nothing else.
A `figma:` line on a story or a feature is not inherited by its tasks: a task is its own brief and compose block, so what it reads never depends on an issue above it that the task does not show.
A story whose code tasks build from a second file puts `figma:` on each of those tasks.
A task with `figma_nodes:` and no `figma:` line reads the project's stored file, and `run` says so in its first lines, one line a task, naming the file key.
`compose spec-check` fails a task with `figma_nodes:` that has neither a `figma:` line nor a stored file, and `compose tasks` warns of it, with the fix `run` would give: a `figma:` line on the task, or `compose figma check --figma <url or key>`.
Otherwise `run` stops that task at its start.
`spec-check --stdin` names no project, so it cannot see a stored file and skips this check.
A fetch that fails stops the task before its first turn.
The stop names the node, the file key it asked, and whether the key came from the task's `figma:` line or from the project's stored file, then gives Framelink's whole error from its start with its `[INFO]` log lines left out.
It says `Figma refused the token (authentication)` only for a 401 or 403 or an invalid token; Framelink's own `Node ... was not found` means Figma answered 404 for that node in that file, so check the file key first.

## Toolchain tasks

A task that sets up a tool verify's `checks` run (its packages, package scripts and config, like a Storybook build or a new lint) adds `kind: toolchain` to its block and has no `after:`.
It leads the chain, and its layer goes below groundwork, so every layer of the stack has the tool and runs the check on its own tree.
A toolchain task that changes a file groundwork changed too stays above groundwork, and the stack says `toolchain task NNN stays above` with the files.
`spec-check` fails a check that runs a package script the base does not define unless a toolchain task owns that `package.json`, and a toolchain task with an `after:`.

````markdown
```compose
id: 001
kind: toolchain
files: package.json, bun.lock, .storybook/main.ts
test: bun run build-storybook
```
````

## What an implementer cannot do

An implementer writes the text files its `files:` name and runs nothing, so a brief never asks it for more.
`spec-check` fails a task whose brief does, and names the route that can:

- A file the task removes goes under `delete:`, and `run` removes it.
- A rename is `delete:` the old path, `files:` the new one, and `reads: <rev>:<old path>` when its content moves.
- A new dependency names the package file and its lockfile in `files:`.
  The implementer may then run its package manager, and nothing else: `bun`, `npm`, `pnpm` or `yarn` with `install` or `add <package>[@version]`, or `uv lock`, `uv sync` and `uv add <package>`.
  The manager is the one whose lockfile the task names, or whose lockfile sits at the repo's root or beside the package file.
  A `package.json` with no lockfile gets npm, and a `pyproject.toml` with no `uv.lock` gets none.
- A file only a program can make (an image, a font, a build output), or any other command, is a hand task, below.

The implementer may always read the repo's package files (`package.json`, `pyproject.toml`, `composer.json`, `go.mod`, `Cargo.toml`, `Gemfile`): the root's own, and the nearest one above each of its files.
Its prompt names them and says to import only what they declare.
For a test or story the task creates, the prompt also names one existing file of the same kind in the same directory to write it like (`card.test.mjs` for a new `menu.test.mjs`).
So a brief never names a test library or environment the package files lack.

## Hand tasks

A change nobody can write a red test for (removing tests, a rename, a config edit) is built by hand on its own branch.
Give its issue a compose block with `kind: hand`, and a `files:` line for what it touches.
Its `test:` command is the check that shows the change holds, and it needs no `protected:` line.
`run` and `quick` never dispatch it.
It is stacked on the layer before it, `compose done` records it, and `verify` and the stack count it, so verify runs above its branch and reviews its diff.
An issue labelled `Task` with no compose block stays a hand task the CLI does not know: it has no id, so it is never stacked or verified.

````markdown
```compose
id: 009
kind: hand
files: tests/test_load.py
test: python3 -m unittest tests.test_load
```
````

## Right-sized

A dispatched task is ready when it meets all four of these (a `kind: hand` task is never dispatched, so the file and brief size caps do not apply to it):

- It touches one or two files.
- It has one test command, and it runs only the task's own check (its test file, or a name filter on it; with no test, the cheapest existing check), never the whole suite.
  When another open task writes to the same test file, the command filters by this task's test names (`-t`, `-k`, `-run`, `--grep`), or the other task's red cases fail this task's gate until they land; `spec-check` and `compose tasks` flag a whole-file command on a shared file.
- It has at most five criteria.
- Its test fails on HEAD.

If you cannot write the test, it is not a task yet.

A test that pins a line width or exact text puts that text in the task's brief, wrapped line by line as the test expects.
A model cannot count columns, so a brief that only states the limit fails every attempt.

## Sync

`compose sync` reads the feature, its stories, and their tasks from Linear with the workspace's key (read-only, descriptions whole) and stores them.
`compose sync --stdin` takes JSON of this shape instead, for scripts and tests:

```json
{"feature": {"id": "ENG-123", "title": "...", "description": "<the feature's description, plan included>"},
 "issues": [{"id": "ENG-124", "title": "...", "description": "<brief + compose block>", "status": "Todo", "blockedBy": ["ENG-125"]}]}
```

A state of Linear's canceled type (Canceled, Duplicate, Won't Do, or a team's own) reads as Canceled: its issue is no task, and as a blocker it holds nothing.
A payload piped to `sync --stdin` or `spec-check --stdin` has no state type, so it reads the status `Duplicate` and `Won't Do` (Linear's own canceled-type states) as Canceled too.
For a team's own canceled-type state, give the issue, or the blocker, `"statusType": "canceled"` beside its `status`, or the status `Canceled` (or `Cancelled`).
`cancel --into` never leaves the issue in `Duplicate`: Linear may file it there once the duplicate relation exists, so `cancel` reads it again and moves it back to Canceled.

`sync` refuses a feature other than the one `linear.json` names, a block without `id` or `test`, and an id used twice.
`run`, `verify`, `resume`, `bench`, and `tasks` read what was last synced, so the team lead syncs right before each.
`sync` keeps the tasks that name this repo and prints `  elsewhere: <id> <linear id> in <repo>` for each task of another repo, whether or not the project lists this repo yet.
This repo's name is `"repo"` in `.compose/linear.json` when set, else its origin's `<owner>/<name>`, so a fork whose origin is not the canonical name sets `"repo"` to the canonical one.
A repo with no name at all (no origin and no `"repo"`) keeps every task.

The CLI writes to Linear only to keep states true, and only when the active workspace has a Linear key.
The team lead writes everything else on Linear with `compose linear`.

`.compose/<project>/` holds only the CLI's files.
Those are `linear.json`, `verify.json`, `results/`, the Lavish pages, and the Frame0 design file.
Nothing about the work is written to a file in the repo.
