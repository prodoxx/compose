# Verify

Verify gives you confidence that a stack works before anyone reviews it or pushes it.
It runs on your machine, pushes nothing, and makes no network calls except to model APIs and Linear (the tickets' state and `## Evidence` tables).
The exceptions are your own settings: `submit_after_verify` pushes a stack that passed, and evidence on GitHub pushes it after every full verify, both only once every story criterion has its proof ([Proof](#proof), [Evidence on GitHub](#evidence-on-github)).

Run it with `compose verify --project <name>`.

## Side by side

Verify works on several things at once, so a long stack does not go through it one task, one layer and one case at a time.
`verify_parallel` is how many: `--parallel N`, else `verify_parallel` in `verify.json`, else `verify_parallel` in `~/.compose/config.json`, else its `parallel`, else 6.
The first line of a verify says it: `verify start project=<name> fix_rounds=2 parallel=6`.

| What | Side by side |
|---|---|
| Route catch-up, acceptance | One task per slot: each task's own issue and model call. |
| Review | The perspectives, and the packs of a diff too big for one reviewer. |
| e2e | Shards, each a whole stage in a worktree of its own ([e2e shards](#e2e-shards)). |
| Fix round | One fixer per group of findings, each in a worktree of its own ([Fixers side by side](#fixers-side-by-side)). |
| Layer checks | One layer per worktree. |
| Risk | One call per layer. |

Nothing two of them share is written by both.
A shard, a fixer and a layer check each stand in a side worktree of their own: a copy of the CLI's worktree with the same installs, env files and `.compose`, leased when the work starts and handed back to the treehouse pool when the verify ends.
Whatever a fixer left uncommitted in a side worktree is discarded when it is handed back, so a fix that edits a file the feature changed cannot stop the hand-back.
Every side worktree is tried even when one cannot be handed back; that one is named in the log and stays leased, and the verify still ends with its own verdict.
When the pool has no slot left, verify says `verify worktrees  N of M` with the reason and works in what it has, down to the one worktree it always had.
`--parallel 1` is the old verify: one of everything, in order.

## Config

Verify reads `.compose/<project>/verify.json`.

```json
{
  "checks": ["uv run ruff check .", "node --test 'tests/**/*.test.js'"],
  "docs": ["README.md", "DESIGN.md"],
  "perspectives": ["correctness", "security", "spec", "docs"],
  "jev_acceptance": true, "acceptance_threshold": 0.6, "acceptance_gate": true,
  "e2e_setup": "python -m server.server --port $E2E_PORT &", "e2e_setup_wait": 3, "e2e_env": {"API_KEY": "..."},
  "e2e": [{"name": "signup", "url": "http://127.0.0.1:$E2E_PORT/", "goal": "Sign up as a new user.",
           "assert": "python .compose/<project>/e2e/check_signup.py"}],
  "review": true, "review_base": "main",
  "review_context": "Design facts reviewers must respect."
}
```

`commit_convention` (`{"types": [...], "example": "feat: ..."}`) makes every commit the CLI makes, and every teammate brief, start with a type prefix: tests are `test`, docs `docs`, dependencies and config `chore` or `build`, fixes `fix`, the rest `feat`.
`checks` also gate `compose stack --submit`: each layer is checked on its own tree, and a failing layer refuses the submit.
A fix round, a submit of a stack whose layers all have their pull request open and hold the tasks they were submitted with, checks the top only; any other submit checks every layer.
The layers with a command to run are checked side by side, each in a worktree of its own, up to `verify_parallel` at a time (`layers start N layer(s), M with a command to run, K at a time`).
A layer's lines print together, bottom up, once it and the layers below it are done.
Every layer is checked even after one fails, so the refusal names each layer that fails on its own tree, and one fix covers them all.
When the failing command is green on the top layer, the refusal says `it passes on the top layer: this layer needs a commit from above it`.
A full `verify` runs the same gate once its stages pass (a smoke run, `--review-only`, and a verify with no open layers do not): it stands the review layers as a submit would, with the tasks a submit would hold left out, runs the layers' checks, and prints `layers FAIL  N of M layer(s) fail on their own tree` with each refusal, so a layer that only fails on its own tree is found by the verify and not by a separate submit for each one.
When every layer passes and the project's review is on, the same run judges how risky each layer is to merge: one call to the review model per layer (side by side), on that layer's own diff (from the ref the layer was cut on, never from a review base that sits behind it, so the commits its upstream gained are not read as the layer's), told the tasks it holds and the review findings still open on its files.
Each answer prints as a `risk` line (`risk   medium  layer 2 of 3 (...)  <one sentence>`) and is kept in `results/risk.json`, where `compose stack` reads it for the PR's `## Risk Assessment`.
The levels are no-mistakes' own: low is well-bounded or straightforward, medium is safe to merge first with follow-ups, high should not be merged without a person's explicit approval.
A layer whose own diff is unchanged is not judged again (`--fresh` judges all), and a call that fails prints `risk   not assessed` and never fails the verify.
`compose stack --submit` judges the layers the same way before it writes the PRs' text, so a layer changed since the last verify still has a current `## Risk Assessment`, even on a PR whose body a person edited (only that section is rewritten).
It pushes and registers nothing, moves the `layer-NN` branches the way `compose stack` does, and a command green on a layer's tree is not run again by the submit that follows.
`"layer_checks": false` in verify.json turns it off.
If the layers cannot stand (a conflict, a base ahead of its remote), verify prints `layers not checked` and the verdict stays the stages'.
The top layer runs every check and the `test` of the tasks it is the lowest layer for.
A task is tested on the lowest layer that holds its code and every test commit written for it.
That is the layer with its code, unless a test appended to a shared file had to follow an earlier test into a higher layer: then the task is tested there, where its test exists.
A lower layer runs the `test` of the tasks it is the lowest layer for and the cheap checks, the ones that are not a whole test suite, so the full suite runs once, on the stack as a whole.
A lower layer that does not define a check's package script yet (bun, npm, pnpm or yarn says the script is missing) skips that check with a `layers later` line, so groundwork below a tool's setup passes when its toolchain task could not go under it; the top runs every check, so a script no layer adds still refuses the submit.
A green result is kept by the git tree sha it ran on and its command, in `results/green/`: a check, the full suite or a task's `test`.
When the same command is asked for on the same tree, verify, the run's pass gate and the layer gate take the result and print `<check> green on tree <sha12> at <time>, not rerun` without running it.
A red or unknown result is never kept or reused, and a layer whose tree differs from every green one runs as before.
`--fresh` on `verify` and `stack --submit` runs everything again.
After a rebase or a stack rebuild, run one full suite on the top of the stack and the final verify, never one per layer.
A failing test that fails on the stack's base too, in a test or module the stack does not change, was red before this work: the submit goes on and the test is listed as accepted.
A test that passes on the base, or that the stack touches, refuses the submit, as does a failure that names no test or a base run that timed out.
A base run that timed out or names no failing test is never taken for red: the refusal names the failing tests and says they cannot be told from new ones.
In `compose run`, after each attempt whose own test passes, the checks that are not a whole suite and the `test` of every task whose `files` or `protected` the attempt changed run on the task's tree (`task_checks` in verify.json, a list of its own, replaces `checks` as the source of those checks, so a check only verify should run can stay under `checks`), and a check that passes there is never run on the base.
Only when a check fails after the task does `run` take the checks on the task's base, in a scratch clone of it, once per base commit; a base run that timed out is not kept.
Each check prints a `<id> checks  `<command>` after the task, up to <N>s` or `on its base` line before it starts, and a `timed out` line past the limit, so a long check never leaves the log silent.
When that base run is unknown, a failing test outside the task's reach is run on the base tree, and it is accepted only when it fails there too.
A task whose base run is unknown there as well is rejected as a regression, with a line naming the test and the reason, and gets no further attempt.
`land_method` (`squash`, `merge`, or `rebase`; default `squash`) is how `compose land` merges each PR.
`submit_after_verify` (`true`; default off, and only the JSON value `true` turns it on) is the product owner's standing go to push a verified stack, kept for the project in `.compose/<project>/verify.json`.
With it on, a full `verify` that passes runs `compose stack --submit` itself: a plain push of the layers and one PR each, opened ready for review, with no `--update` and no `land`.
Verify's own exit code is unchanged.
Nothing is pushed while a story criterion waits for its proof ([Proof](#proof)).
If the submit stops, it is tried no more: a layer that needs `--update` (a force push with `--force-with-lease`) or a base ahead of its remote is reported to the team lead as `needs-user`, any other stop as `blocked`, and the force push stays the product owner's go.
`submit_after_verify`, `push_stack`, `force_push_stack`, `pr_ready` and `land` can also be set for a workspace or the config's top level, and the most specific level wins ([config.md](config.md#standing-permissions-and-review-policy)); `force_push_stack` is the newer name of `force_push`.
`force_push` (`true`; default off, and only the JSON value `true` turns it on) is the product owner's standing go for the force push as well, and turns `submit_after_verify` on with it, unless `submit_after_verify` is `false` in the same file: an explicit `false` wins, a passed verify keeps the stack local (the log says so, and `compose status` shows `submit_after_verify off`), and `force_push` still covers a `compose stack --submit --update` you ask for.
With it on, the submit after a passing `verify` runs with `--update`, so a layer whose open PR changed is pushed with `--force-with-lease` instead of stopping, and the team lead runs `compose stack --submit --update` for the project without asking.
It never covers `--overwrite` (commits on GitHub that compose did not push), `land`, or a base ahead of its remote.
`compose status` shows the setting on the project's lines, and `compose away` and `compose yolo` show it beside `push:`.
The verify decides once whether it pushes, and records that in `results/verify.json` as `submit`: `running` while its own submit is in progress (with `submit_pid`, so a dead process never reads as running), then `pushed` or `stopped: <why>`, or `off` when it was not going to push.
The watch's `verify passed` line and `compose status` read that record, never the setting as it is now: they say `verified and pushed`, `push stopped: <why>`, or `nothing pushed (submit_after_verify was off when this verify ran)`.
A `verify.json` written by older compose code has no `submit`, so the line says that verify recorded no push decision, and `compose status` says that the last passed verify did not submit the stack while the setting is on now, and to run `compose stack --submit`.
`early_push` (`true`; default off, and only the JSON value `true` turns it on) is the product owner's standing go to push each layer of the stack as a ready PR while `compose run` still builds the rest, and to force push it with `--force-with-lease` when a fix below it rewrote it.
Each time a task passes, the layers of the tasks that have passed are submitted as ready PRs, after the layer checks and bottom up, so the stack on GitHub never has a gap; a layer that changes later is pushed again with a lease.
It never covers `--overwrite`, a base ahead of its remote, a head compose did not push, a criterion without its proof ([Proof](#proof): a project whose stories are labelled pushes nothing before the verify that proves them), or `land`.
The first submit that goes through, by `early_push`, by a verify or by `compose stack --submit`, starts `compose reviews`, which handles the AI reviewers' comments on the project's PRs until every PR is merged or closed.
Without it `run` says once, when a task passes, that early push is off, and the layers go up at `compose stack --submit`; a `--no-stack` run pushes nothing and says nothing.
`ai_reviewers` (a list of bot logins, such as `["copilot-pull-request-reviewer", "greptile-apps"]`) names the AI reviewers of this project, in place of the ones compose detects on the repo's recent PRs; a name that is not a known AI reviewer is dropped with a line, so a person's login never gets a reply or a fix.
`evidence` (`"linear"` or `"github"`) is where this project's `## Evidence` tables are written, in place of `evidence` in the config (the workspace's, else Linear); any other value stops `run`, `resume`, `verify` and `stack` before they start ([Evidence on GitHub](#evidence-on-github)).
With it on GitHub, every full `verify` pushes the stack once its criteria have their proof ([Proof](#proof)) and writes the tables on its PRs, so `submit_after_verify` adds nothing.
`review_base` is the branch the project's work is reviewed and stacked against: `init` records the branch the project started from.
One that names no branch (a project made before init recorded it holds `main`, also in a repository whose trunk is `master`) reads as the repository's default branch.
`fix_model` names the model of the fix rounds, in place of `models.fix` in the config (Opus by default), and `fix_last_resort` and `fix_stuck_minutes` the model that takes over once they are stuck, and when ([Fixers side by side](#fixers-side-by-side)).
`verify_parallel` is how many tasks, layers, e2e shards and fixers this project's verify works on at once ([Side by side](#side-by-side)).
`e2e_parallel` is how many e2e shards it runs; `1` keeps every case in one stage ([e2e shards](#e2e-shards)).
`browser_host`, `verify_host`, `verify_e2e_on` and `local_runs` choose the machine for this project's verify, its e2e stage and its hand tests, in place of the same keys in the config ([config.md](config.md#where-verify-and-hand-tests-run)); a stage on a verify host runs one stage, with no shards.
`database` records the database targets the project started on, one entry per git-ignored env file and variable (`{".env DATABASE_URL": "localhost:5433/dtt"}`: host, port and name, never the credentials); `init` writes it, or the first `run` or `verify` of an older project.
A start stops while a target differs from the record or an env file sets one the record lacks, until the user confirms the new target and the entry is updated, so no run touches a database the user did not confirm.
`env_file` replaces `~/.compose/.env` for this project.

## Stages

Verify works on the tasks that were built.
A task that was held (`compose hold`), waits on a blocker, or was never dispatched has no layer in the stack, so it is not judged for acceptance or design, has no fixer, runs no `test:`, and its brief is left out of the review's plan.
Verify says how many it left out: `verify skip  2 task(s) not built (held, waiting or never run), not judged, fixed or tested: 646, 647`.
A task counts as built when its `results/<id>.json` has any status but `held` or `blocked_by_...` (a failed task is judged), when Linear has it Done, or when it is a design task.

1. **checks** runs lint, unit tests, and smoke checks.
   These are exact and cheap, so they run first.
   A fix round runs only the `test:` commands of the tasks whose files its fix changed, and the full checks once, after every other stage passed.
   A fix that changes a file no task names runs the full checks.
2. **review** makes one fast-model review per perspective.
   A diff over one reviewer's cut (150000 characters) is not cut there any more: it goes out in packs of whole files, each reviewed side by side (`review N packs of whole files`), and the result is every pack's findings.
   A pack's plan lists the tasks that own its files first, because a reviewer reads only the start of a long plan.
   **Incremental review (#577).**
   The review remembers what it read: when it ends with no tool error and no unjudged claim, the project's `results/reviewed.json` keeps the stack top it read (`tip`), the fork point of the stack from its review base (`merge_base`) and the confirmed findings still open there.
   The next review, in the next verify or in the next fix round of the same verify, reads only the diff from that tip to the stack top (with 10 lines of context around each hunk, and a note to the reviewers that the rest of the stack was reviewed already), so a one-layer fix costs one small review instead of the whole stack's.
   It reads the whole stack instead, and its `review` line says why, when there is no record, the record is damaged, the fork point moved (the base moved or the stack was rebased onto another base), the recorded tip is no longer in the stack (rebased or rewritten), or `--full-review` is set.
   The `review` line names the range and its size: `incremental from <sha>: <n> characters of diff in <m> file(s)` or `whole stack (<why>): <n> characters of diff`, also kept as `range` on the review in `results/verify.json`.
   A tip that already is the stack top costs no model call.
   Findings left open carry over: a confirmed finding (held ones too) in a file the new diff did not touch stays open, is printed as `carried`, still fails the review when it is high and goes to a fixer like any other; one in a file the diff touched is put to the reviewers again, who are told it and judge it against the new code, so it ends when the change fixed it and is raised again when it did not; one dismissed since is dropped.
   A finding dismissed with `review --dismiss` stays dismissed in an incremental review as in a whole one.
   The limit: a reviewer sees no code outside the diff, so a change that breaks a file it did not touch is not found by it; `compose verify --full-review` reads the whole stack again when you want that.
   The jev acceptance, the design stage and the layer risk read their own diffs as before.
   Each high or medium finding then gets a confirmation call that must quote the wrong line and say how it must read.
   A quote that is not in the code, or a line that must read as it already does, drops the finding, and only confirmed highs fail.
   The reply is read from the first object that holds the verdict, whatever prose or fence surrounds it, and asked once more when it has none.
   A claim whose reply is still unusable is shown as `unjudged` with the reply's first 300 characters in its evidence and dropped, and it does not fail the stage.
   Each confirmed finding is printed with an `id` (a hash of its file and its words).
   A finding that is false is dismissed with `compose review --project <name> --dismiss <id>[,<id>] --reason "<why it is false>"`, which runs no review.
   The dismissal is kept in the project's `dismissed.json` and written on the feature issue's ledger as a `review` row with source `dismiss`, and every later `verify` and `review` leaves a finding with that id out (it shows as `dismissed`, with the reason, in the output and in `results/verify.json`, and the review row on the ledger counts it and gets a `dismissed` row of its own).
   The confirmation call is also told what was dismissed and why, so the same claim in other words is rejected: the dismissals on the claim's own file come first, then the latest others, 20 in all.
   Remove the entry from `dismissed.json` to bring the finding back.
3. **jev** asks one MET / NOT_MET / UNCLEAR question per acceptance criterion.
   Each task is judged on its own change: the diff of its branch against the layer below it (the review base for the lowest), limited to its `files` and `protected`, so a later task's change to the same file is never counted against it.
   A task with no branch in the stack is judged on its hunks of the project's whole diff, never the reviewers' pack, which is cut at 150,000 characters.
   When a criterion names in backticks something the change does not hold (a class on a line the task left alone), the task's files follow the change whole, as they are at the verified tip, so a criterion about what a file contains is judged on the file.
   A criterion about built output no source file holds stays `unclear`: a passing test of the task proves it, else the team lead dismisses it.
   A task that changed none of its files is judged on those files as they are; lockfiles and other generated files are left out.
   A task with no code at all is not asked: its criteria are `unclear` with the note `none of its files is in the diff or the repo`, and only its passing test proves them.
   It is never judged on another task's code.
   Code over 30,000 characters is cut at a whole line and ends with a mark that says the tool cut it.
   A busy provider (HTTP 429, 502, 503 or 504) is asked again after 2, 5, 10 and 20 seconds, or after its `Retry-After` up to 60, before the call counts as an error.
   A NOT_MET above the threshold is checked by a second call that reads the same code and answers `{"evidence": str, "violated": bool}`: the lines that break the criterion, then whether they do.
   A criterion the code satisfies, an absent thing that should be absent included, is `violated: false`, and a `violated: true` whose evidence quotes no line of that code is not a violation: the criterion stays `unproven`.
   Failures above the threshold that the second call confirms become findings and fail the stage; `"acceptance_gate": false` makes the stage advisory.
   A criterion that stays unproven (an UNCLEAR), or a judge call that errors, prints as `warn` at any setting: it never fails verify and never goes to the fix round.
   A second call whose reply is still not that object after one stricter retry (a `violation` key for `violated`, say) is the model's slip and not a defect of the code: only that row is held.
   It is printed as `unjudged` with its task, its criterion, and the model's reply (the first 300 characters), is neither a finding nor a reason to fail the stage or to start a fix round, and is asked again at the next verify, since a verdict is kept only when every call answered.
   A story that has such a row stays In Progress until a verify judges it, with or without `acceptance_gate`.
   Any other failed second call (the provider is down, say) stays a stage `error` that names the first task and criterion it failed for, and a refused payment still stops the stage.
   Each task's verdict is kept in `results/acceptance/<id>.json` with the commit it judged, keyed by the task's title, criteria, the hunks of its files, and the question the second call is asked, so a verdict kept from another question is judged again.
   The next verify reuses it, and asks jev nothing for that task, while the key matches and `git diff` shows the task's `files` and `protected` unchanged since that commit; it prints `jev    acceptance N of M tasks unchanged since their last verify, not rejudged`.
   Only a settled verdict is reused: every row is MET, proven by a passing test of the task, or dismissed.
   A kept row that is none of these is first matched to its task's ledger again (a test may cover it since), and when it still is not settled the task is asked again, with `jev    acceptance N task(s) unchanged but rejudged` naming it; a kept UNCLEAR is never repeated for ever.
   A row no passing test event covers says so in its `note` when the task has a passing event that names other criteria: a criterion reworded after the test ran voids the old events, so the task's test has to run again (`compose run`) for the new words to be covered.
   Every criterion that is not settled, a NOT_MET included, is printed with an `id` (a hash of its task and its words); one a passing test of the task proves is printed as `proven` with the test's ledger event and no `id`, and one already dismissed prints none, since neither needs a dismissal.
   The id printed and the ids `review --dismiss` takes come from one rule (`fc_review.dismissable`), so verify never prints an id the command refuses.
   `compose review --project <name> --dismiss <id>[,<id>] --reason "<why the criterion is met>"` dismisses it like a review finding: the reason is kept in `dismissed.json` and written on the feature issue's ledger as an `acceptance` row with source `dismiss`, and every later verify shows the row as `dismissed`, with the reason, and passes it.
   A criterion reworded on Linear is a new row with a new id.
   When a fix round changes nothing for a confirmed NOT_MET (with `acceptance_gate` on), verify says so and names the dismissal, before it ends with "Unresolved after the fix budget".
   A verdict that judged nothing (a judge error, an unusable reply) is never kept, and `--fresh` rejudges every task.
   **Story criteria (#558).** One more request per story, after the tasks, judges the story's own criteria: those a built code task names in its `covers:` line, each against the stack's own diff of the files of the tasks that name it, so a line a later task replaced is never judged (the line that holds a story names the commit and the branch that was judged: the stack top, not the layer branch that is submitted), with the same confirmation call and re-ask for a NOT_MET, the same kept verdicts and the same dismissal ids (the task is `story-<issue id>`).
   A criterion only a design or an unbuilt task names is `skipped`.
   The rows replace the last verify's in `results/story_acceptance.json`, with the commit judged; a verify that judges no story (or whose story judge failed) removes the file.
   The roll-up (`run`, `resume`, the end of verify, `clean`) reads it: a story stays In Progress, and says which criterion and why, while one of its criteria is a NOT_MET the confirm call confirmed, was not judged, or has no row because the story changed since, and not dismissed, proven or MET.
   An UNCLEAR holds nothing.
   A story that has no row in the file (built before this, or verify not run yet) is not held, so no story is stranded.
   The story's rows print like the tasks', with ids that `compose review --dismiss` takes; a dismissal frees the story at the next roll-up without a new verify.
   With `acceptance_gate` on, a confirmed NOT_MET on a story criterion labelled `auto`, or on a criterion of a story with no labels, fails verify and goes to the fix round like a task's.
   A later `FAST` verify skips the judge, so a verdict that failed nothing could never be cleared by the small fix that answers it.
   One on a criterion labelled `hand` fails nothing: its hand test verdict decides it.
   A confirmed NOT_MET of an older tip keeps holding its `auto` criterion while the criterion's words are the same, until `compose verify` at STANDARD depth or deeper judges it again or it is dismissed; the line says so.
4. **design** compares the code of every task that has `figma_nodes:` with the node it names.
   The acceptance stage hunts for a line that breaks a criterion, so a build with none of the node's styling passes every criterion about words; this stage asks for a match with the design.
   It reads the Framelink JSON `run` kept for the task in `results/figma/nodes/<file key>-<node>.json` (fetched again only when it is missing), so the build is held to the design the implementer was given.
   Each visible element of the node becomes one line of facts: its fill, stroke, radius, padding and gap, a text's font, size, weight, line height and colour, and a component instance's variant.
   The fast model reads those facts next to the task's own files as they are at the verified tip and lists each property the code plainly sets otherwise or does not set at all.
   A class, token or component whose value the code does not show is never a mismatch.
   A row must name an element of the node, a value its facts hold, and a line the code holds, or it is dropped; a second call must then confirm it, like a review finding.
   A confirmed mismatch fails the stage whatever `acceptance_gate` says, since no test covers the look, and goes to the fix round with the design's value.
   Each one is printed with an `id` (a hash of its task, element and property), and `compose review --project <name> --dismiss <id> --reason "<why the code carries it>"` dismisses a false one.
   When the node holds more than the task builds (a page drawn as a backdrop), `compose review --project <name> --only <task> --dismiss-node <node id> --reason "<why>"` leaves that frame and everything under it out, here and in `compose figma match`, once for every later verify.
   Each verify prints what was left out, and the node itself cannot be left out.
   A node that cannot be read, or a model that cannot be asked, is a `TOOL ERROR` and fails the stage: a design nobody compared is no pass.
   The verdict is kept in `results/design/<id>.json`, keyed by the node's facts, the code and the questions, and reused while they are the same; `--fresh` asks again.
   The stage reads code, not pixels.
   For each task whose rendered build no e2e case measures it prints `unmeasured [<id>] the rendered build was not measured against node <node>, only its code was read`.
   With `--skip-review` it prints `design warn  figma_nodes on task <id>: build not compared to the design`, so a pass never reads as a match by silence.
   An e2e case measures the rendered build when its `assert` is `compose figma match` ([Measuring a build against its Figma node](#measuring-a-build-against-its-figma-node)).
5. **e2e** has jev drive a real browser to each case's goal.
   Then the case's `assert` checks the real DOM or log.
   A failed case is printed with an `id` (a hash of its name, and its driver, assert, goal and url as `verify.json` holds them, so a case that changes gets a new id).
   A failure that is not the build's fault is dismissed with `compose review --project <name> --dismiss <id> --reason "<why it is false>"`, like a review finding.
   The dismissal is kept in `dismissed.json` and written on the feature issue's ledger as an `e2e` row with source `dismiss`.
   The next verify still runs the case and shows it as `dismissed`, with the reason, in the output and in `results/verify.json`.
   A dismissed case fails nothing and no fixer is sent to it, and a tool error is never dismissed.
   Once the case changes the dismissal no longer applies, so a real regression is not hidden for ever.
6. **fix** sends confirmed findings to fixers ([Fixers side by side](#fixers-side-by-side)).
   Protected files are reverted, and the stages rerun for up to `--fix` rounds before they escalate.
   A confirmed finding in a file a lower layer's task lists and the top task does not is held for the team lead: it is printed as `held` and still fails the review, but no fix round starts for it, because a fix commits on the top layer and the round would be reverted for the lower layer's file.
   Dismiss it when it is false, else cut a top task that lists the file.
   Findings the fixer can land still go to it, and a round with nothing but held findings is skipped.
   A round is discarded when it answers no reproduced failure: it must change a failing check, or remove a line a confirmed finding cites.
   A round that answers a confirmed finding by adding code, with no failing check before it, is kept when it changes a file the finding names and its own new test fails without the rest of the fix and passes with it.
   A fix for a confirmed NOT_MET that fails verify, a task's or a story's, is kept when it changed a file, like one for a failed e2e case: the next round's judge says whether the criterion is met now.
   A fix commit holds only the files the fixer changed: never the agent wiring (`.claude/settings.json`), which a session hook rewrites, nor files a check left behind.
   Uncommitted changes of your own skip the fix, so a bad fix can always be reverted.
   A verify passes only once the full checks pass on the final code, so the fixes' scoped tests never hide a regression.

Review, jev, and e2e run in parallel after checks.
Every run ends with time and cost per provider.

## Parts of the pipeline

Three flags run one part of the pipeline at the point in the work where it pays off.
None of them fixes anything or reconciles Linear, and none writes `results/verify.json`.

`compose verify --project <name> --prove` runs before `run`, once the acceptance tests are collected.
It runs every e2e case headless against the project branch as it is before `run` (trunk, the groundwork stubs and the tests, with each case's own setup and seed), once and without the retry.
Each case must fail, and only because the feature is missing.
A failure is classified from jev's stop reason, last steps, and final page: rules first (the page did not load, the user landed on a login page, jev skipped the password field, the assert script crashed, the harness failed, then the assert's own `ASSERT FAILED` line, which is "feature missing"), then a fast model that reads the rest and must find the app working up to the point the feature should appear.
A case whose assert prints that line gets the same class on every prove, whatever jev did on the way; the model only judges cases without it.
A case that fails for the environment (page did not load, login failed, a blocking overlay such as a cookie banner or tour, seed missing, wrong path), one the model cannot tell apart from that, and one that already passes all fail the step with the reason.
Prove refuses once the stack holds the feature.
After a re-plan, `--prove --only <ids>` (the tasks to redo) runs the cases on the stack cut below the first of those tasks: the layers under them are the app, and the redone work is what the cases must find missing.
It records `results/prove.json`.

Prove also lints the cases for the real flag path.
Every variant of a flag or experiment needs at least one case that reaches it through the real assignment (a seeded user, the flag service).
A page whose cases all carry a URL override (a query or fragment key such as `variant`, `experiment`, `flag`, `force`, `bucket`, or a whole-word `ab`, `ff`, `exp`) is reported, and so fails the step.
One case on the same path without an override covers it.
A case that must force the variant says why in `"url_override": "<reason>"`; an empty reason is itself reported.

`compose verify --project <name> --review-only` runs right after `run`.
It runs the review, the jev acceptance and the design stage, with no checks, e2e, or fix rounds, and records `results/review.json`.
Findings then arrive while the stack is fresh, as tasks to fix, instead of after the whole pipeline.

`compose verify --project <name> --prototype` runs right after `run` too.
`verify.json` lists the screens that must match the prototype, one entry each:

```json
"prototype": [{"name": "settings", "url": "http://127.0.0.1:$E2E_PORT/settings", "goal": "Open the settings page.",
               "reference": "Frame0 page Settings", "must_match": ["icons", "empty state copy", "row spacing"]}]
```

It drives jev to each screen of the built app at the top of the stack and keeps the screenshots in `results/prototype/e2e/`.
It writes one report, `results/prototype.md`: per screen, the reference, the capture, and a `- [ ]` line for each `must_match`.
The reader opens both images and ticks the lines, and a mismatch becomes a task before the first full verify.
It fails only when a screen cannot be reached; whether it matches is for the reader to decide.

## Evidence

Every task issue on Linear has an `## Evidence` section that only the CLI writes (with evidence on GitHub the same tables are a comment on each PR instead, see [Evidence on GitHub](#evidence-on-github)).
It is the table of the evidence that counts for the task, the 60 newest rows.
The CLI rebuilds it after each write, so a hand edit is lost.
`compose sync` leaves it out of the task's brief.
On a task with no issue nothing is recorded.

The rows themselves stay on your machine, in `.compose/<project>/results/evidence.jsonl`: one JSON row per line, with the issue it was recorded on (`issue`) and when (`at`).
That file is the record.
Every reader (the table, what counts, the proof, route catch-up) reads it, a row saved twice is read once, and no row is ever posted as a comment, on Linear or on GitHub.
A `resume` needs nothing else: it reads the same file, `results/runs.json` and the task results.

````
{"event_id": "3f9a1c0b7d42", "run_id": "a1b2c3d4e5f6", "commit_sha": "9c1e0f...", "task_ids": ["003"], "criterion_id": ["003.1:5d41402a"], "phase": "red", "source": "run", "result": "fail_expected", "fails_on_base": true, "detail": "test fails before the change", "issue": "ENG-4", "at": "2026-12-04T01:00:00.123456Z"}
````

An older compose posted the rows as `Evidence: <source> <phases>` comments on the issue.
The first time a project reads an issue's rows, those comments are read into the file once, each row with its comment's time, so a project started before keeps the rows that count for it.
`results/evidence-adopted.json` lists the issues already read; without a Linear key nothing is read and the issue is tried again later.
`compose clean` removes the file with the rest of the project's results; the tables on Linear stay.

| Key | Holds |
|---|---|
| `event_id` | The first 12 hex of the sha256 of the other keys |
| `run_id` | The task's run id; empty on a row about the whole feature |
| `commit_sha` | The commit the row was recorded on; empty when it has none |
| `task_ids` | The tasks the row covers; empty when it covers none in particular |
| `criterion_id` | `<task id>.<order>:<first 8 hex of the sha256 of the criterion text>` for each criterion covered; empty means all of the task's criteria |
| `phase` | `red`, `attempt`, `final`, `case`, `checks`, `scoped`, `e2e`, `review`, `acceptance`, `design`, `sufficiency`, `done`, or `cost` |
| `source` | `run`, `prove`, `verify`, or `done` |
| `result` | `pass`, `fail`, `fail_expected`, `error`, `skipped`, `unclear`, `dismissed`, `proven`, `unproven`, or `contradicted` |
| `fails_on_base` | `true` for a test that must fail before the change, `false` for one that passes, else `null` |
| `detail` | One line, scrubbed of secrets, at most 160 characters |

A `fail_expected` is a test that failed as it should before the change (the red check, or a prove case that fails because the feature is missing); any other failure is `fail`.
An `error` is a tool error or a jev that gave up: it is never a `pass`, and never counts as proof.
`skipped` is a stage that did not run, and `unclear` is a criterion jev could not call.
`proven`, `unproven`, and `contradicted` belong to `sufficiency` rows, which also carry `cites` (event ids) and `needs`; older compose code wrote them, nothing writes them now, and a ledger that holds them still reads.
`cost` is informational: it is never evidence for a criterion.

### Who writes rows

| Writer | Rows | On |
|---|---|---|
| `run` | `red`, `attempt` (one per test run), and `final`, when a task finishes | the task issue |
| `verify --prove` | `case`, one per e2e case | the feature issue |
| `verify` | `checks`, `e2e`, and `review` | the feature issue |
| `verify` | `scoped`, `acceptance` (one per criterion) and `design` (one per task with `figma_nodes:`) | each task issue |
| `compose done` | `done` | the task issue |

`verify` writes a task's `scoped`, `acceptance` and `design` rows in one batch per task, and writes nothing for a task whose rows are all reused from an earlier verify: its rows are in the file already.

### What counts for a task

A row counts for a task when all of these hold:

- Its run id is the task's current one.
  A row on the feature issue that names the task, or no task, counts by revision alone.
- Its revision is current: the commit is the task branch's tip, or the task's `files` are unchanged between that commit and the tip, so a rebase alone voids nothing.
  A `fails_on_base` row counts while the task's `protected` files are unchanged since its commit.
  A row with no commit counts by run id alone.
- Its criteria are current.
  Editing a criterion changes its id, so rows that named only the old text stop counting.

`run --redo` mints a new run id for every task it dispatches, so earlier rows leave the table.
No row is deleted.
A `resume` keeps the run id.

### When the file does not take a row

Only a disk that cannot be written (full or read-only) leaves a row unsaved: it is kept in memory with one line naming it, the run goes on, and the next write for that issue writes the waiting rows first.
A table on Linear that cannot be rewritten is said in one line and never fails anything; the next write rewrites it.

`verify` tries the waiting rows once more before it decides.
If any is still unsaved it never passes: it prints `verify FAIL  evidence not saved: <ids>` and exits 1.
`compose done` marks nothing done while its `done` event is unsaved: it prints `<tid> not done: its done event is not saved in the evidence ledger; run compose done again`, tries every other id, and exits 1.

### Proof

Each story criterion is labelled `hand` or `auto`, and one rule says which are unproven at the stack top.
Every criterion needs each task that covers it passed.
A `hand` one also needs a met hand test verdict (`compose handtest`) on the code as it stands.
An `auto` one needs the full checks passing at that commit and no confirmed NOT_MET.
A verify runs those checks.
With no `checks` in verify.json no criterion is proven, a `hand` one neither (`verify.json has no checks`).
With `jev_acceptance` set to `false` no `auto` criterion is proven (`the acceptance judge is off in verify.json (jev_acceptance)`).
Both hold the push and the roll-up; a judge stage that a `FAST` verify skips is no missing proof.
On a submit that is a fix round, the layer gate's pass on the top layer counts as theirs.
A fix round whose layer's pull request cannot be read after those checks stops with one line and pushes nothing; run the submit again.
A review fix that an older compose left on `refs/compose/<project>/review/<task>` is not carried over by the update: it ends escalated, and the team lead starts it again.
A criterion the team lead dismissed counts as proven, and one no passed task covers yet is not judged.

Every verify, at any depth, prints the answer after its stages: `proof  ok`, or `proof  N unproven` with a line per criterion that says why.
`M stories unlabelled: compose route labels them` counts the stories the rule cannot judge; they hold nothing.
`M stories have tasks without covers: their criteria cannot be judged; add covers: to the task blocks` counts the labelled stories whose tasks name no criteria at all (planned before `covers:`).
They hold nothing either, `compose handtest` and the submit print the same line, and the hand test walks every criterion of such a story.
It also prints `verify WARN  the acceptance judge is off in verify.json` when `jev_acceptance` is `false`, and `verify WARN  verify.json has no checks` when `checks` is empty.

While a criterion is unproven:

- Its story stays In Progress.
  The rule is judged again before every roll-up: when a task passes or is done by hand, at the end of a run and of a verify, at `clean`, which judges at the stack top it was last judged at, and when a hand test verdict clears the story's last criterion.
  A task added on top moves the stack top, so an `auto` story goes back to In Progress until the next verify, or the next roll-up after a fix round that passed the checks there.
  A design task that finishes counts one roll-up late.
- `compose stack --submit` pushes nothing: `submit refused: 2 criteria unproven`, each criterion, and the hand test's command when it can prove one.
  On a fix round it refuses at once for what the checks cannot prove (a hand test, a task not built, a confirmed NOT_MET, a missing label), then runs them on the top, then judges every criterion again.
- A verify that would submit pushes nothing: `verify passed: 2 criteria wait for their proof, nothing pushed`.

A criterion that waits only for a task of another repo holds its story but not the push: that task is Done once it is merged, so the stacks of two repos would wait for each other.
No flag overrides it.
The watch says how many criteria wait for their proof in place of In Review.
A hand test verdict, a passing verify, or a dismissal clears a criterion.
`compose review --dismiss JOB-1:AC2 --reason "<why it counts as met>"` dismisses an unproven criterion by its story and number, a `hand` one too when no browser can be used.
The dismissal is kept in `dismissed.json` under the id of the criterion's words, so an edited criterion needs its proof again.
Dismissing a `hand` criterion is the product owner's decision: an agent asks first and puts their words in `--reason`.
A dismissed criterion stays visible: every verify's proof lines, `compose status` and the submit print `N criteria dismissed:` with one line each (story, criterion, reason).
`compose status` shows `proof N unproven` with the first three, then the dismissed ones, from `results/proof.json`.

### Evidence on GitHub

`evidence` set to `"github"`, in the workspace's config or the project's `verify.json` (the project's wins), puts the `## Evidence` tables on the stack's GitHub pull requests instead of the Linear issues.
The rows stay in the same local file; the other Linear comments (a task's passed or failed note, its retrospective) stay where they are.

Each PR has one comment that starts with `<!-- compose:evidence -->`: a table per task in its layer (what counts for the task, as on Linear), and on the top layer's PR the whole feature's (checks, e2e, review, prove cases, cost).
Compose adds it on a PR that has none and rewrites it in place when it changed, so a hand edit is lost.
A PR that refuses it is named in an `evidence github:` line, and the next verify or submit writes it.

PRs always open ready for review, never as drafts:

1. Every full `verify`, passed or failed, then runs `compose stack --submit`: new layers open as ready PRs, after the same layer checks as any submit.
   It waits while a story criterion has no proof ([Proof](#proof)): nothing is pushed, and the rows stay in the local file until the submit that goes through.
   A layer whose open PR changed stops the submit unless `force_push` or `early_push` is `true` in `verify.json`, which push it with `--force-with-lease`.
   A stop is reported to the team lead as `submit_after_verify`'s is.
2. Then each PR's table is written.

Every `compose stack --submit` that goes through also marks the PRs compose opened as drafts before PRs opened ready (`gh pr ready`), so reviewers see them, and writes the tables once the PRs are up.
A smoke run and `--review-only` touch nothing on GitHub; the next full verify's tables include their rows.

### Linear endpoint

`LINEAR_URL` replaces the Linear GraphQL endpoint (`https://api.linear.app/graphql`) for the CLI's Linear calls, except the key check of `doctor` and the preflight.
An e2e case points it at a fake server on `$E2E_PORT` to drive `run` with nothing written on Linear.

## Fixers side by side

A fix round deals its findings to fixers, so one slow or wrong fix does not hold the others.

- Review and acceptance findings go by the task that owns the file (`files:`), else by the file.
- The failed checks are one group, the failed e2e cases one, and the design mismatches one, because several of those mostly share one cause.
- Each group gets a fixer in a side worktree stood on the stack top, up to `verify_parallel` at once (Claude Code fixers also stop at `claude_parallel`).
  Its prompt holds its own findings, and the first line of each finding the other fixers hold, which it must leave alone.
- Each fix is judged alone, by the rules of a single fixer: it stays in the stack's files, on the top layer, and answers something in its own group's part of the report.
- The fixes that stand are carried to the stack top in the groups' order, one commit each.
  A fix that no longer applies there, because an earlier one changed the same lines, is left out whole: `fix    [e2e] left out: it does not apply on top of the fixes before it`.
  Its findings come up again in the next round's stages.
- A fixer is told the lines the earlier rounds of this verify removed and added, and a round is rejected when it puts back a line an earlier round removed: `put back lines an earlier round removed (...): a finding and a task criterion disagree, and the team lead decides which stands`.
  Without that, a finding and a criterion that contradict each other make one round remove a line and the next restore it.
  Only restoring counts: a round that rewrites a line an earlier round added is refining it.
- A rejected fix is left out the same way and kept in `rejected_fixes` with its `group`.
  The round goes on when one or more fixes were committed, and verify ends FAIL when none was and one was rejected.

With one group, a width of 1, no stack, or fewer than two side worktrees, the round is one fixer in the verify worktree, as before.

Opus fixes by default: every round's model is `fix_model` in `verify.json`, else `models.fix` in the config, else `claude:claude-opus-5-5` at high effort.
A weak fix costs a whole round of every stage, so no round starts on the fast implementer unless you name it.
The review uses the same default (`models.review`).

Fable is the last resort, and only for fixes: `fix_last_resort` in `verify.json`, else `models.fix_last_resort`, else `claude:claude-fable-5-2` at medium effort.
It takes a round only once the fixers are stuck, never the first one:

- `fix_stuck_minutes` (default 20, in `verify.json` or the config) after the first fix round began, when verify still fails, it takes the rounds left: `fix    stuck after 21m of fixing: <model> takes the rounds left`.
- When the `--fix` rounds are spent and verify still fails, it gets one last round: `fix    stuck with the fix rounds spent: <model> takes one last round`.
  So a verify with `--fix 2` may run a third fix round, and no round follows the last resort's.

`"fix_last_resort": false` in `verify.json`, or `"fix_last_resort": null` under `models`, turns it off, and `--fix 0` starts no fixer at all.
A session of another harness (Codex, say) with no fix model named keeps its own: the implementer's fallback, one step up each round.

## e2e shards

The e2e cases are dealt to shards round robin, so each shard keeps the order of its own cases.
There are `e2e_parallel` shards when `verify.json` sets it, else `verify_parallel` up to 4, and never more than the cases: each shard is a dev server and a Chromium.

- The first shard runs in the verify worktree, each other one in a side worktree on the same commit, made ready with the same `install` and `generate`.
  Paths in `e2e`, `e2e_setup` and `e2e_env` that name the verify worktree are moved to the shard's own.
- Each shard is a whole stage: its own `$E2E_PORT` and `$E2E_CLIENT_PORT`, its own `e2e_setup`, its own browser and profile.
- A case that passes in a shard has passed.
- A case that does not pass in a shard is not a verdict yet, because another shard may have changed something they share (one database, one seeded user).
  It prints `e2e    again ... it runs again alone, and only that run counts`, and runs again alone in the verify worktree once every shard has ended.
- A tool error is retried once in its shard, as before, and is not run again alone.
- `results/verify.json` keeps one record per case in the cases' order, with `again_alone: true` on a case that ran twice.

Cases that only work in one order, each leaving the state the next one needs, set `"e2e_parallel": 1`.
`--prove` and `--prototype` always run one stage.
Verify shards only in the CLI's own worktree; on a plain checkout with no stack it runs one stage.

## e2e rules

- Each stage, and each shard of one, gets fresh ports `$E2E_PORT` and `$E2E_CLIENT_PORT`.
  Verify expands them in every value of a case (`url`, `goal`, its `env`) and in `e2e_env`, and sets them for `e2e_setup`, `setup`, `driver`, and `assert`.
  Never hardcode a port.
- Each check in `checks`, and each task's `test:`, gets `$TASK_PORT`, `$TASK_CLIENT_PORT` and `$TASK_DB_PORT`, three free ports of its own.
  A test that starts a server or a database (DynamoDB Local, say) binds those, so two tasks, or two projects' verifies, never meet on a fixed port such as 8100.
- Start servers in `e2e_setup` with a plain `&`.
- The cases start once every port `e2e_setup` names (`$E2E_PORT`, `$E2E_CLIENT_PORT`) accepts a connection, waiting up to 60 s, or `e2e_setup_wait` if longer.
  A setup that names neither, such as a browser of your own on a pinned port, waits a fixed `e2e_setup_wait` seconds.
  A case's own `setup` works the same way with `setup_wait`.
- A case's own `setup`, for a jev case as for a driver case, starts before that case and ends after its `assert`.
  Use it for what one case needs alone, such as logging in a different user.
- Keep driver and assert scripts under `.compose/<project>/e2e/`.
- Each stage launches its own Chromium with a throwaway profile, so verify never touches your real Chrome.
  The browser is headless, because an unattended verify runs while the display sleeps, and a headed Chromium then stops painting.
  Where the stage runs, and where its browser opens, follows `verify_host` and `verify_e2e_on` ([config.md](config.md#keys)): a browser on the browser host is always headed, and one on the verify host is unless `"e2e_headed": false` says so (that machine is kept awake).
  Set `"e2e_headed": true` to watch the browser on this Mac; on macOS the whole verify keeps the Mac awake with `caffeinate -dims -w <pid>`, headless or not, so the machine does not sleep under it.
- When the stage ends, it stops everything it started.
  That covers setup processes, its browser and that browser's harness daemons, and anything listening on its ports.
  A SIGTERM or SIGHUP to verify ends them too.
  A verify killed outright ends nothing, so the next stage ends the browser of any verify that is gone.
- When verify runs at the stack top in a slot under the main checkout, every absolute path in `checks` and the e2e config that points into the project worktree or the main checkout is moved to that slot, once.

## jev cases

A case without a `driver` runs jev to its `goal`, then runs its `assert`.
The `assert` runs after every jev run, also one that gave up, crashed, or hit its limit, so an assert that resets the app for the next case always runs.
It runs while jev's tab is still open, so it can read the page jev left over `BU_CDP_URL`; jev closes the tab once it ends.

An assert checks that the app is in the state the case needs first (signed in, no banner or overlay, seed present).
When it is and the feature's part is absent, it prints a line starting `ASSERT FAILED` (then one line per missing thing) and exits non-zero; `prove` reads that as "feature missing" without asking a model.
When the app is not in that state, or the script itself broke, it exits non-zero without that line, so the environment rules and the model decide.

jev never sends a password to a model.
To log in through a form, name the field's value in `secrets`, keyed by the field's label, and keep the value in the environment, for example in `e2e_env` or `~/.compose/.env`:

```json
{"name": "billing", "url": "http://127.0.0.1:$E2E_PORT/login", "goal": "Log in as e2e@example.com and open Billing.",
 "secrets": {"Password": "$E2E_PASSWORD"}, "assert": "python .compose/<project>/e2e/check_billing.py"}
```

jev types the value itself, so it never reaches a model, jev's history, its result, or verify's output.
A literal value is refused; name an environment variable.
Without a matching secret, jev skips the password field, and its stop reason names the field it skipped.

A jev run that does not reach its goal ends `blocked` (or `error`, for a crash) and reports `TOOL ERROR`.
A `blocked` stop reason says how many controls and how much text the page had, so a page that never drew (`0 controls and 0 characters of text`) is told apart from a model that gave up.
jev waits for a page that draws after load before its first choice, and does not end on BLOCKED while the page is empty or still changing.
The `e2e` line then names jev's stop reason, and the next lines show the page it stopped on and its last steps.
`results/verify.json` keeps every step of the run, and `results/e2e/<n>-<case>/` keeps a screenshot of each step of a case that did not pass.

A failing check keeps its whole output in `results/checks/` (named on its `check` line and as `output_file` in `results/verify.json`, whose `output` is only the last 3000 characters).
The `check` line in the verify log also shows the last 20 lines of that output.
`check_artifacts` in verify.json lists folders or files, relative to the repo (for example `e2e/test-results`), that a failing check's tool writes; each is copied beside the saved output into `results/checks/<name>-artifacts/`, so the next round's run does not wipe it.
The reflect and every fix round read the check's failing tests (unittest's `FAIL:` and `ERROR:` lines), then the end of the output, then that path.

When the harness itself fails, for example a jev or browser crash, a missing tool, or a port in use, verify reports `TOOL ERROR` and retries once.
It never sends that failure to a fix round.
A review whose confirmation call fails, with no confirmed high, is the same: the `review` line says `TOOL ERROR` and names the error, and `FAIL` stays for a confirmed high.

A case with a `driver` command runs the project's own browser driver instead of jev.
That driver still gets the stage's browser in `BU_CDP_URL`.
What the driver starts and leaves running, such as a browser its own `bp launch` started, stays up until the case's `assert` has run, however long the start took, and is ended after it (or at once when the driver fails).
When no case needs a browser, for example drivers of a terminal app, set `"e2e_browser": false`: the stage then launches none and sets no `BU_CDP_URL`.

## Measuring a build against its Figma node

`compose figma match --project <name> --only <task id>` measures the page a `bp` browser shows against the task's `figma_nodes:`.
It is made to be an e2e case's `assert`, and needs no script:

```json
{"name": "resume card matches its design", "url": "http://127.0.0.1:$E2E_PORT/resume", "goal": "Stop on the resume page with no resume uploaded.",
 "assert": "compose figma match --project <name> --only 012"}
```

The goal brings the page to the state the node shows (the node is one state: Empty, not Uploading).
The assert reads the browser on `BP_PORT`, which the e2e stage sets, and measures every shown element: what the browser computed, in px and sRGB, whatever the code wrote (a `rem`, an `oklch()` colour, a Tailwind class).
A text of the node is the built element that shows its words.
Those words are the plain text of the node: Framelink writes a run with its own style, such as a bold link in a sentence, as `{ts1}**Create an account**{/ts1}` (and `*italic*`, `~~strike~~`, and a link as its words in square brackets followed by its address in round ones), and the markup is removed before the words are looked up, so the sentence matches the page's `New to Jobscan? <a>Create an account</a>`.
Framelink writes a backslash before an asterisk, bracket, brace or similar character the designer typed, and that character stays as typed.
The style of the run itself, such as its bold weight, is not compared with the built inner element.
A frame is, of the built elements that hold every text under it and no other text of the node, the one that carries most of its properties, so one `div` may stand for a frame and the wrapper frame around it.
It compares only what the design gives an element: a frame's fill, stroke, radius, padding and gap, and a text's font, size, weight, line height and colour.
A stroke may be a border, an outline or a zero-offset `box-shadow` ring, and a gap is the space between the children however the build makes it.
Lengths may differ by 1px, a font size by 0.5px, a colour channel by 2.
Any other difference is a row of the table it prints (element, property, design, built, built element), and it exits 1, so the case fails like any failed assert and the table goes to the fix round.
Stdout shows the first 20 rows; the whole table is in `results/design/<task id>.match.txt`.
When under half the node's texts are on the page it prints a line starting `ASSERT FAILED`, which `--prove` reads as "feature missing".
It reads open and closed shadow roots, so the UI of a browser extension in a closed root counts (it measures through `bp eval --closed`).
It says what it did not measure: a frame with no text under it cannot be found on the page, and sizes, positions, effects, images and icons are not compared.
`--node <ids>` measures those nodes instead of the task's (with `--figma <url or key>` for a file other than the stored one), `--page <id or part of the url>` picks the page when several are open (default: the one that shows most of the node's text), and `--root <css selector>` limits the measuring to one element.
Outside verify, `bp launch <url>` on a port of your own and the same command measure a page by hand.

## A browser of your own

When the stage's own browser is not enough, for example a page that needs a browser extension loaded, launch that browser in `e2e_setup` and point the cases at it with `e2e_env`.

```json
{
  "e2e_setup": "BP_PORT=9333 bp launch about:blank --ext path/to/dist --profile .compose/<project>/bp-profile",
  "e2e_setup_wait": 4,
  "e2e_env": {"BU_CDP_URL": "http://127.0.0.1:9333", "BU_NAME": "bp9333"}
}
```

Drivers and asserts get `BP_PORT` set to that browser's port, so a plain `bp` call reaches it.

## jev

`jev/` is the browser agent the e2e stage drives.
It came from [jev-ultrafast](https://github.com/browser-use/jev-ultrafast) at `05b841f`, and it holds the library (`jev_ultrafast/`) and its tests, nothing else.
verify and `bp goal` both run it as `python -m jev_ultrafast <url> <goal>`, which ends with a `JEV_RESULT` line and exits 0 only when the goal is done.

- It is its own uv project (Python 3.12+, `browser-harness`, `httpx`), so `bin/compose` stays standard library only.
- The CLI runs it with `uv run` from `jev/` and passes `~/.compose/.env` when it exists.
- You run its tests with `cd jev && uv run pytest`.

jev-ultrafast keeps the demo CLI, its web UI, the examples, and the scripts.
