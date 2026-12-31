#!/usr/bin/env python3
"""compose: a frontier model plans, parallel fast implementers build, a local
pipeline verifies. Stdlib only.

Layout inside any repo (all of .compose/, graft/, and .trail/ are git-ignored;
`init` ignores them before anything else, nothing here is committed):
  .compose/<project>/linear.json   {"feature": "<Linear issue>"}: the plan is
    its description, its tasks are issues under it
  .compose/<project>/verify.json    local verification config
  .compose/<project>/results/       tasks.json (the team lead's Linear sync),
    one JSON per task run, verify results
  .compose/<project>/worktrees/     one git clone per task
  .compose/<project>/design.f0      the project's Frame0 wireframes; frame0/ is
    its own Frame0 instance's data
Nothing is pushed. The only network calls are the model APIs.
"""
import argparse, os, signal, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fc_cost, fc_mcp  # noqa: E402
import fc_core, fc_proc, fc_readguard, fc_libapi, fc_green, fc_gate, fc_auth, fc_config, fc_compact, fc_transcript, fc_snapshot, fc_compactlog, fc_tasks, fc_linear, fc_linear_cmd, fc_prd, fc_delivery, fc_factorystate, fc_buildgos, fc_buildgo, fc_recover, fc_factoryturn, fc_lead, fc_factory, fc_claude, fc_accounts, fc_choice, fc_links, fc_access, fc_models, fc_route, fc_quick, fc_herdr, fc_fleet, fc_worktree, fc_layers, fc_blockers, fc_stack, fc_change, fc_frame0, fc_f0pages, fc_ask, fc_decide, fc_hooks, fc_pin, fc_reports, fc_manager, fc_compactor, fc_crew, fc_toolbug, fc_browser, fc_init, fc_ready, fc_clean, fc_framelink, fc_figmatree, fc_figma, fc_key, fc_taskbase, fc_briefs, fc_handtest, fc_buildercheck, fc_reconcile, fc_format, fc_implement, fc_shrink, fc_jev, fc_accept, fc_fixround, fc_layergate, fc_detach, fc_verify, fc_taskreview, fc_evidence, fc_ghevidence, fc_ship, fc_trust, fc_reviews, fc_prove, fc_run, fc_status, fc_tiers, fc_tierpin, fc_budget, fc_spec, fc_watch, fc_rewake, fc_history, fc_yolo, fc_bench, fc_setup, fc_update, fc_readiness, fc_retro, fc_reader, fc_stages, fc_waiting, fc_show, fc_repos, fc_linearws, fc_repolist, fc_ground, fc_machines, fc_fleetview, fc_autoland, fc_wake, fc_hostrun, fc_usage, fc_artifacts  # noqa: E402

DETACHED = fc_detach.DETACHED

def follow(cmd, log):
    """Run cmd detached, writing to log, and stream the log here until it exits; return its exit code. The work is double
    forked into its own session under launchd: a closed herdr tab makes Claude Code kill its background task's whole process
    tree, and that must end only this follower. Ctrl-C here stops the work too."""
    log, done = Path(log), Path(f"{log}.exit")
    log.write_bytes(b"")
    done.unlink(missing_ok=True)
    env = os.environ | {"COMPOSE_DETACHED": "1", "PYTHONUNBUFFERED": "1"}
    group = os.fork()
    if group == 0:
        try:
            os.setsid()
            if os.fork() == 0:
                out = os.open(log, os.O_WRONLY | os.O_APPEND)
                os.dup2(out, 1)
                os.dup2(out, 2)
                os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
                os.execve("/bin/sh", ["/bin/sh", "-c", '"$@"; echo $? > "$0"', str(done), *cmd], env)
        finally:
            os._exit(0)
    os.waitpid(group, 0)  # the middle process exits at once; its pid stays the work's process group
    def ended():
        try:
            os.killpg(group, 0)
            return done.exists() and done.read_text().strip() != ""
        except (ProcessLookupError, PermissionError):  # macOS answers EPERM for a group left with only its zombie leader
            return True
    with open(log, "rb") as f:
        while True:
            try:
                finished = ended()  # before the read: everything the work wrote is in the log once it has ended
                chunk = f.read()
                if chunk:
                    sys.stdout.write(chunk.decode(errors="replace"))
                    sys.stdout.flush()
                if finished:
                    code = done.read_text().strip() if done.exists() else ""
                    return int(code) if code else 1  # no code: it was killed before it could write one
                if not chunk:
                    time.sleep(0.2)
            except KeyboardInterrupt:
                fc_detach.interrupt_work(group)

def detach(a):
    proj = fc_core.project_dir(argparse.Namespace(repo=a.repo, project=a.project))
    fc_update.refuse_while_running(a.cmd, proj, a.repo)  # before the log below is emptied under the one still writing it
    log = proj / "results" / f"{a.cmd}.log"
    log.parent.mkdir(exist_ok=True)
    print(f"[{fc_core.now()}] {a.cmd} runs in its own session; it outlives this terminal. Log: {log}", flush=True)
    sys.exit(follow([sys.executable, *sys.argv], log))

def main():
    fc_proc.nice_floor()  # compose and every child it starts inherit niceness 10 or more
    fc_proc.on_termination(fc_core.remove_scratch)  # a SIGTERM or SIGHUP still removes the scratch configs and ends what timed started
    if len(sys.argv) > 1 and sys.argv[1] == "timed":
        return fc_implement.cmd_timed(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "hostrun":  # what a verify host is asked to run (fc_vhost); no subcommand help, never typed by hand
        return fc_hostrun.cmd_hostrun(sys.argv[2:])
    ap = argparse.ArgumentParser(prog="compose", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<command>", parser_class=fc_core.SubParser)
    for name, fn, help_ in (("doctor", fc_ready.cmd_doctor, "check every tool and skill file compose depends on; one MISSING line each, exit 1 when a required one is absent"),
                            ("setup", fc_setup.cmd_setup, "install and configure everything compose needs, one question at a time on a terminal; --yes takes every default and never prompts"),
                            ("update", fc_update.cmd_update, "pull this checkout --ff-only (rebasing commits only it has), relink the links compose owns, run doctor; refused while a run or verify is live"),
                            ("init", fc_init.cmd_init, "create .compose/<project>/ skeleton"),
                            ("run", fc_run.cmd_run, "dispatch tasks to parallel implementers (pi by default)"),
                            ("verify", fc_ship.cmd_verify, "local no-mistakes-style pipeline: checks, confirmed fast-model review, jev e2e, auto-fix loop"),
                            ("reviews", fc_reviews.cmd_reviews, "watch the project's open PRs for AI reviewer comments: answer the invalid ones, send the valid ones to their task, answer and resolve them once the fix is on GitHub; --once polls once"),
                            ("review", fc_taskreview.cmd_review, "the diff review of one task's change (--only ids) or of a commit range (--range base..tip), recorded on the task's Linear issue"),
                            ("bench", fc_bench.cmd_bench, "frozen task set x models: pass rate, attempts, p50/p95 time, cost per task"),
                            ("resume", fc_run.cmd_resume, "continue a run or verify that stopped on PAYMENT REQUIRED"),
                            ("done", fc_status.cmd_done, "record tasks the team lead finished by hand: --only ids --note why"),
                            ("sync", fc_linear.cmd_sync, "store the feature and its tasks, read from Linear with the workspace key; --stdin reads them as JSON instead"),
                            ("linear", fc_repolist.cmd_linear, "read and write Linear with the workspace key: get | list | create | update | comment | cancel | labels | project | repos | doc | next-task-id | whoami | users | teams | states | projects | attachments | download | assign | delete-comment"),
                            ("tasks", fc_spec.cmd_tasks, "the task list to review before dispatch: ids, titles, files, after, tests; warns on shared files"),
                            ("route", fc_route.cmd_route, "route each task: a workflow and a depth, project policies first, Jev for the rest; --recalculate recomputes"),
                            ("quick", fc_quick.cmd_quick, "pin check-only on tasks, stories, or the feature, then route them"),
                            ("spec-check", fc_spec.cmd_spec_check, "check the synced feature, its stories, and its tasks against the spec; --stdin reads the sync JSON"),
                            ("ready", fc_linear.cmd_ready, "mark the stories and features that can start now with the Ready label in Linear, and print them"),
                            ("delivery", fc_delivery.cmd_delivery, "the product delivery plan across features: seed | order | reconcile | tracks; reconcile makes Linear follow it"),
                            ("prd", fc_prd.cmd_prd, "the product's PRD, planned before the delivery plan: status | seed | check | write; check runs the builder check on a draft, write needs the product owner's words"),
                            ("ground", fc_ground.cmd_ground, "planning grounding for a feature: build indexes the Linear tickets, documents, PRs and branches relevant to it and prints a brief of at most 40 lines; ask <query> searches that index or reads what it left out; end"),
                            ("factory", fc_factory.cmd_factory, "the build loop over the repo's Linear project: start | stop | status | watch | pace | plan | decline | night | day | digest; it builds ready stories in roadmap order, by day at a set pace and overnight within your limits"),
                            ("readiness", fc_readiness.cmd_readiness, "judge whether stories are specced well enough to build (Jev, a stronger model for technical ones) and unblocked; what is missing is asked under each story's ## Open questions"),
                            ("projects", fc_status.cmd_projects, "list every project (feature) with its task progress"),
                            ("cost", fc_status.cmd_cost, "tokens per teammate session and per run provider; --json"),
                            ("status", fc_status.cmd_status, "projects and every task's state, attempts, time, cost, stack layer"),
                            ("fleet", fc_fleetview.cmd_fleet, "what each project builds and what waits for review: the feature, task progress, and the stack's PRs with their repo, title, risk and Linear page; --json for a host's panel"),
                            ("watch", fc_watch.cmd_watch, "block until a task finishes, an agent blocks, a run ends, or verify finishes; print one event line and exit"),
                            ("top", fc_status.cmd_top, "check out the stack top in the CLI worktree for manual testing; --detach to release it"),
                            ("stack", fc_ship.cmd_stack, "cut unmerged task branches into review layers (verify.json review_layer_lines, default 300) as one gh stack on the real base; --submit checks each layer on its own tree, then pushes and opens one PR per layer"),
                            ("reword", fc_ship.cmd_reword, "list the stack layers' commits with the ones that break the commit rules flagged; --set SHA=MESSAGE rewords one and rebuilds the layers (never pushes)"),
                            ("land", fc_autoland.cmd_land, "merge the submitted stack bottom up with gh pr merge, rebasing and retargeting each next PR; prints the plan, acts only with --yes, or with --policy when the `land` standing policy allows the stack"),
                            ("trust", fc_trust.cmd_trust, "the trust log, one entry per merged stack of what the product owner's check found that the guardrails missed: per kind of work, stacks, findings, escapes and a tier suggestion; `trust found <PR> \"<what>\"`, `trust escape <PR> \"<what>\"`"),
                            ("clean", fc_clean.cmd_clean, "the post-merge step: remove task clones and merged branches, move the tasks proven merged to Done in Linear and roll their story and the feature up, and remove a merged project's worktree and branch"),
                            ("groundwork", fc_briefs.cmd_groundwork, "print the groundwork teammate's brief; --extra adds the project's notes"),
                            ("explore", fc_briefs.cmd_explore, "print the explore teammate's brief (a fast trail-only map of an existing repo); --extra adds notes"),
                            ("trail", fc_init.cmd_trail, "set trail up in the project's worktree again: wire it for Claude Code and build the graph"),
                            ("architect", fc_briefs.cmd_architect, "print the change-of-course architect's brief for --change <id> (step 8); --extra adds the project's notes"),
                            ("planner", fc_briefs.cmd_planner, "print the planner teammate's brief; --issue is the ticket (default: the project's feature); --extra adds the project's notes"),
                            ("buildercheck", fc_buildercheck.cmd_buildercheck, "print the builder check's brief: a fresh builder reads --issue (default: the project's feature) cold and reports the ranked questions it would still need answered; --extra adds the project's notes"),
                            ("handtest", fc_handtest.cmd_handtest, "start the hand test of the stack top on the unproven `hand` criteria: a driver teammate uses the feature in a browser as a user would, a QA teammate watches its screen and pane, records a verdict per criterion and sends edge cases; --print shows the briefs, --verdict records one verdict"),
                            ("testcrews", fc_briefs.cmd_testcrews, "start one test-writing teammate per task in parallel from the groundwork contract"),
                            ("designer", fc_figma.cmd_designer, "print the designer teammate's brief; --figma stores the file key, --extra adds notes"),
                            ("designcrews", fc_figma.cmd_designcrews, "start one design-NNN builder per open design task"),
                            ("triage", fc_run.cmd_triage, "fast-model look at each passed task: clean or flag (run does this at its end)"),
                            ("reflect", fc_change.cmd_reflect, "screen the settled decisions against evidence with Jev: HOLDS | BROKEN | UNCLEAR per line"),
                            ("hold", fc_change.cmd_hold, "hold tasks back from dispatch while the plan changes: --only ids|--rests-on refs --reason why; --release ids|all"),
                            ("away", fc_yolo.cmd_yolo, "the product owner is away until their first message: [--push] [words] enters, `decided \"<q>: <a>\"` logs an answer taken, --clear-words empties the words, `digest` prints the digest, `off` prints it and archives"),
                            ("yolo", fc_yolo.cmd_yolo, "the engineering manager answers until an explicit off, and the product owner may steer: [--push] [words] enters, `decided \"<q>: <a>\"` logs an answer taken, --clear-words empties the words, `digest` prints the digest, `off` prints it and archives"),
                            ("change", fc_change.cmd_change, "start | done | undo | keep|part|discard <task id> [--files a,b] a change of course: what changed in Linear and why, undoable; settle paused work"),
                            ("retro", fc_retro.cmd_retro, "the project's task retrospectives (what each missed task's attempts did and why); --task NNN one in full; --learnings a trail learning drafted from them; --history the pass rates over every run of the repository by model, route and tier"),
                            ("stages", fc_stages.cmd_stages, "follow a verify's stages from a pane of the Herdr app or Rex, where no pane per stage exists: compose opens one itself in the project's `verify` tab (hosts.md)"),
                            ("decisions", fc_decide.cmd_decisions, "print the project's pending-decisions page: every open question with its recommendation and when it was asked, then the decisions to confirm; --issue picks another map"),
                            ("decide", fc_decide.cmd_decide, "record the product owner's decisions on the map (--new \"<decision>\" --closes Q1, --drop Q2, or --accept-all) with their words attached: --quote \"<what they said>\"; without it, under away or yolo as unconfirmed, or with --ruling as compose's own call on an easily reversible decision; it prints the open questions left"),
                            ("waiting", fc_waiting.cmd_waiting, "print what waits on the product owner across the projects of this session, at most seven lines (--all prints every item, --footer the session footer); `waiting no WAIT<n> --quote \"<their words>\"` answers a go or trust item with no"),
                            ("show", fc_show.cmd_show, "print the saved output of the last run or verify (`show run|verify`), or with --line one summary line of it"),
                            ("ack", fc_waiting.cmd_ack, "mark a waiting item seen: it stays on the list until it is closed and leaves the footer; a report's pane stops showing blocked"),
                            ("reconcile", fc_reconcile.cmd_reconcile, "the one-time cleanup of a messy Linear project: list | check --file | show | apply --go | notices"),
                            ("crew", fc_lead.cmd_crew, "start | list | focus | stop teammates, the sessions in the project's space of its terminal host (the team lead, the architect, helpers); restart the team lead fresh from its handoff; prompt | read | keys one teammate (or any agent by --agent), the same command in herdr, the Herdr app and Rex"),
                            ("report", fc_crew.cmd_report, "a teammate session reports up: working | needs-user | blocked | done, with one line"),
                            ("tool-bug", fc_toolbug.cmd_tool_bug, "file a tool bug (file): scrub --body and post it on the maintainer's machine or with --approved, else save a draft; --comment N or --new skips the search"),
                            ("toolsmith", fc_briefs.cmd_toolsmith, "print the toolsmith teammate's brief for the project's newest tool-bug entry"),
                            ("tier", fc_tierpin.cmd_tier, "pin a story's or the project's tier: compose tier --project <slug> [--story <id>] cheap|standard|frontier|no-frontier|clear"),
                            ("budget", fc_budget.cmd_budget, "set a project's frontier spend limit: compose budget --project <slug> frontier <dollars>"),
                            ("usage", fc_usage.cmd_usage, "what each subscription has left and what the work cost, today and in all, by piece of work and by kind; needs no repo; --json for a host's panel"),
                            ("artifacts", fc_artifacts.cmd_artifacts, "the Figma, Linear, GitHub and document links in each project's tickets and in managers' conversations, as JSON for a host's panel; needs no repo"),
                            ("models", fc_models.cmd_models, "--probe: clear the day's cached model probes and probe the crew models again"),
                            ("frame0", fc_f0pages.cmd_frame0_pages, "up | draw | export | save | down the project's own Frame0 (wireframes in .compose/<project>/design.f0): nothing of Frame0 runs until up; draw runs a JSON list of frame0 tool calls in one go; export writes pages as PNG files; pages | move | delete | links | lint list, reorder, remove, and check its pages"),
                            ("figma", fc_figma.cmd_figma, "check | tree | judge | match | publish: store the target Figma file key, prove Framelink reads it, record the plan's limits; save a task's node tree; judge it with Jev; measure a built page against a code task's nodes; say whether a library publish is pending"),
                            ("teardown", fc_crew.cmd_teardown, "close the project's implementer, verify, and finished teammate tabs (the team lead's done does this)"),
                            ("guard", fc_hooks.cmd_guard, "Claude Code PreToolUse hook: the team lead writes no code (reads the hook event on stdin)"),
                            ("rewake", fc_rewake.cmd_rewake, "Claude Code Stop hook: judge each team lead or engineering manager turn for compaction and park the watches after it; the first event wakes the session"),
                            ("compactor", fc_compactor.cmd_compactor, "Internal: the detached process the Stop hook starts to compact a manager or lead session at an idle moment"),
                            ("reenter", fc_watch.cmd_reenter, "Claude Code SessionStart hook: after a compaction, point the teammate back at its brief, the board, and Linear"),
                            ("compactions", fc_compactlog.cmd_compactions, "the week's compactions across every Claude Code session on this Mac by trigger, context before each, input per session per day, the where-were-we share, and the runs that ended before compacting: --days <n> (default 7) or --since <YYYY-MM-DD>"),
                            ("skillcheck", fc_hooks.cmd_skillcheck, "Claude Code UserPromptSubmit and PostToolUse(Skill) hook: tell a compose session the skill changed since it read it"),
                            ("shrink", fc_shrink.cmd_shrink, "make a small JPEG copy of each image so an LLM reads it for fewer tokens; prints its pixels and bytes before and after"),
                            ("key", fc_key.cmd_key, "take the active workspace's OpenRouter or Linear key, or this Mac's Figma token, from stdin, check it with its service, and save it only when it works"),
                            ("workspace", fc_config.cmd_workspace, f"show workspaces, or switch: `workspace personal` (config: {fc_config.CONFIG_PATH})"),
                            ("access", fc_access.cmd_access, "how agents work on this Mac and the folders you trust: show [--json] [--folder <path>] | set full|checked | trust <folder> | untrust <folder>"),
                            ("browser", fc_browser.cmd_browser, "show, list, set up or turn off the Mac that shows hand-test browsers: `browser list`, `browser <machine>`, `browser off`")):
        s = sub.add_parser(name, help=help_)
        if name == "access":  # no repo or project: it is this Mac's, and no teammate's env is looked up for it
            s.add_argument("action", choices=("show", "set", "trust", "untrust"))
            s.add_argument("value", nargs="?", help="set: full or checked; trust, untrust: the folder")
            s.add_argument("--folder", help="show: also say whether this folder is trusted")
            s.add_argument("--json", action="store_true", help="show: one JSON object (show always prints it)")
            s.set_defaults(fn=fn)
            continue
        if name == "key":  # nor for this one; no `choices`: argparse repeats what it refuses, and that may be a key
            s.add_argument("kind", nargs="*", metavar="openrouter|linear|figma", help="whose key is on stdin")
            s.set_defaults(fn=fn)
            continue
        if name == "fleet":
            s.add_argument("--repo", action="append", help="a folder in the repository to read; repeat it to read several repositories in one call")
        elif name in ("usage", "artifacts"):  # not `repo`: what has one is taken for a command of one project's session
            s.add_argument("--repo", dest="repos", action="append", help=("a folder whose repository is read" + " along with the workspace's" * (name == "usage") + "; repeat it for more"))
        else:
            s.add_argument("--repo", default=".")
        s.add_argument("--project", required=(name == "init"))
        s.set_defaults(fn=fn)
        if name == "init":
            s.add_argument("--here", action="store_true", help="create the project in this checkout instead of its own worktree")
            s.add_argument("--branch", help="name the project's branch (default compose/<project>); on an existing project, renames its branch to this")
            s.add_argument("--key", metavar="KEY", help="the ticket key (JOB-2107) every PR title of the project starts with, whatever its branch is called; also sets it on an existing project")
            s.add_argument("--after", metavar="PROJECT", help="branch from another project's branch (compose/<PROJECT> unless it chose one): a feature that needs that feature's code")
        if name == "doctor":
            s.add_argument("--json", action="store_true", help="what is ready on this Mac as one JSON object, for the app's setup screen: writes nothing, exit 0 whatever is missing")
        if name == "setup":
            s.add_argument("--yes", action="store_true", help="take every default, skip every key, never prompt")
            s.add_argument("--dry-run", action="store_true", help="walk the whole setup and change nothing: every change prints as a would line")
            s.add_argument("--no-keys", action="store_true", help="ask for no key, and do not call a missing one a failure")
        if name == "reviews":
            s.add_argument("--once", action="store_true", help="poll once and exit")
        if name == "compactor":
            for flag in ("--pane", "--role", "--transcript", "--handoff"):
                s.add_argument(flag, required=True)
            s.add_argument("--mode", required=True, choices=("judged", "ceiling"))
            s.add_argument("--restart", action="store_true", help="a team lead: replace it with a fresh one from its handoff instead of compacting it, and compact when that is refused")
        if name == "compactions":
            s.add_argument("--days", type=int, default=7)
            s.add_argument("--since")
        if name == "sync":
            s.add_argument("--stdin", action="store_true", help="read the sync JSON from stdin instead of Linear")
        if name == "linear":
            s.add_argument("action", choices=("get", "list", "create", "update", "comment", "cancel", "labels", "project", "repos", "doc", "next-task-id", *fc_linearws.VERBS))
            s.add_argument("target", nargs="*")
            for flag in ("--body", "--comments", "--json", "--append", "--description", "--any-project", "--fresh"):
                s.add_argument(flag, action="store_true")
            multi = {"--label": "the whole label list (repeat or comma-separate); replaces the issue's labels",
                     "--add-label": "add a label and keep the rest", "--drop-label": "drop a label and keep the rest",
                     "--blocked-by": "the issue's WHOLE blocker set (repeat or comma-separate): every blocker not named is removed; to add or remove one, use --add-blocked-by or --drop-blocked-by",
                     "--add-blocked-by": "update only: add a blocker and keep the rest", "--drop-blocked-by": "update only: remove a blocker and keep the rest"}
            for flag, text in multi.items():
                s.add_argument(flag, action="append", help=text)
            for flag in ("--parent", "--search", "--state", "--priority", "--title", "--file", "--section", "--expect", "--create", "--into", "--out", "--milestone"):
                s.add_argument(flag)
            s.add_argument("--assignee", help="list: only issues assigned to this user; create/update: assign the issue to this user, resolved as `assign` does "
                           "(me, a name, a display name or an email, or none to clear it), an unknown or ambiguous user stops before anything is written")
            s.add_argument("--skip-qa", action="store_true", help="create/update: mark the issue with the team's Skip QA label, when it keeps one: "
                           "nothing a person using the app could test by hand (every task gets it on its own)")
            s.add_argument("--set", metavar="PROJECT", help="project: link the repo to this Linear project (its url, slug or exact name), in .compose/linear.json; Linear is only read")
            s.add_argument("--linked", action="store_true", help="project: print the project the repo is linked to, from .compose/linear.json alone; Linear is not asked")
            s.add_argument("--team", help="project --set: the project's team, needed when it has several; projects --create: the new project's team (a key or a name)")
            s.add_argument("--add", help="repos: list this <owner>/<name> in the project's ## Repos section")
            s.add_argument("--about", help="repos --add: the one line on what lives in that repo")
            s.add_argument("--drop", help="repos: take this <owner>/<name> out of the list")
            s.add_argument("--quote", help="cancel only: the product owner's words, verbatim; the cancel goes ahead under away or yolo, with them logged on the issue")
            s.add_argument("--subsections", choices=("keep", "drop"), help="with --section: keep the section's subsections and replace only its own text, or drop them; "
                           "without it a write that drops a subsection exits")
        if name == "delivery":
            s.add_argument("action", choices=("seed", "order", "reconcile", "tracks"))
            s.add_argument("--file")
            s.add_argument("--quote")
            for flag in ("--dry-run", "--json"):
                s.add_argument(flag, action="store_true")
        if name == "ground":
            s.add_argument("action", choices=("build", "ask", "end"))
            s.add_argument("query", nargs="?", help="ask: a file path, an issue id, PR#<n> or a document title")
            s.add_argument("--feature", help="the Linear feature to ground (default: linear.json's feature)")
        if name == "prd":
            s.add_argument("action", choices=("status", "seed", "check", "write"))
            s.add_argument("--file")
            s.add_argument("--quote")
        if name == "factory":
            s.add_argument("action", choices=("start", "stop", "status", "watch", "pace", "plan", "decline", "loop", "night", "day", "digest", "answer", "prep"))
            s.add_argument("target", nargs="?")
            s.add_argument("--hold")
            s.add_argument("--done", action="store_true")
            s.add_argument("--timeout", type=float)
            s.add_argument("--json", action="store_true")
            s.add_argument("--until", metavar="HH:MM", help="night: when it drains (default factory.night_until)")
            s.add_argument("--budget", type=float, help="night: dollars of real spend before it drains (default factory.night_budget)")
            s.add_argument("--stop-when", help="night: drain once a verified story meets these words")
            s.add_argument("--now", action="store_true", help="stop: at night, stop at once instead of draining")
            s.add_argument("--at", help=argparse.SUPPRESS)
            s.add_argument("--nth", type=int, default=0, help=argparse.SUPPRESS)
            s.add_argument("--ticket", help=argparse.SUPPRESS)
            s.add_argument("--takeover", action="store_true", help="start, watch: take the factory from the engineering manager session that holds it (it is told to stop)")
        if name == "cost":
            s.add_argument("--json", action="store_true", help="print the rows and their total as JSON")
        if name == "usage":
            s.add_argument("--json", action="store_true", help="print the subscriptions, the account and the work as JSON")
            s.add_argument("--manager", action="append", type=fc_usage.manager, metavar="KEY=AGENT:SESSION",
                           help="with --json, add what this conversation used today; SESSION is an id or its log's path; repeat it for more")
        if name == "artifacts":
            s.add_argument("--json", action="store_true", help="print JSON (it always does)")
            s.add_argument("--work", action="append", metavar="WORKTREE", help="of the --repo projects, read and ask about only those in this worktree; repeat it for more")
            s.add_argument("--live", action="store_true", help="ask Linear and GitHub, 5 seconds at most, how the tickets and PRs are now; what is done goes last")
            s.add_argument("--manager", action="append", type=fc_usage.manager, metavar="KEY=AGENT:SESSION",
                           help="add the links of this conversation; SESSION is an id or its log's path; repeat it for more")
        if name == "fleet":
            s.add_argument("--json", action="store_true", help="print the projects as JSON")
            s.add_argument("--live", action="store_true", help="add each PR's state on GitHub (open, draft, merged, closed) and review decision")
            s.add_argument("--state", action="store_true", help="add where each project stands: tasks built, the run, the last verify, what waits on you, each story's progress, the cost")
            s.add_argument("--workspaces", action="store_true", help="print every workspace with its repositories and the active one, as JSON, instead of the projects")
            s.add_argument("--machines", action="store_true", help="print how this Mac, the browser and verify hosts and the machines managers build on are doing (load, memory, what the load guard decides), as JSON, instead of the projects")
            s.add_argument("--manager", action="append", metavar="SESSION", help="print only the projects this engineering manager session drives; repeat it for more sessions")
            s.add_argument("--show-manager", action="store_true", help="take you to --project's engineering manager session in whichever host it sits (Rex, the Herdr app), bring that window forward, and print what happened as JSON")
        if name == "tier":
            s.add_argument("value", choices=(*fc_tiers.PINS, "clear"))
            s.add_argument("--story")
        if name == "budget":
            s.add_argument("tier", choices=("frontier",))
            s.add_argument("dollars", type=float)
        if name == "route":
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350")
            s.add_argument("--recalculate", action="store_true", help="recompute every route, even one whose context is unchanged")
        if name == "shrink":
            s.add_argument("images", nargs="+", help="image files to shrink")
            s.add_argument("--out", default=None, help="directory for the copies (default: <system temp>/compose-shrink)")
            s.add_argument("--max-edge", type=int, default=1000, help="longest edge in pixels")
            s.add_argument("--quality", type=int, default=72, help="JPEG quality, 1-100")
        if name == "quick":
            s.add_argument("ids", nargs="+", help="task ids, task or story Linear ids, or the feature id")
        if name == "spec-check":
            s.add_argument("--stdin", action="store_true", help="read the sync JSON from stdin instead of the project's cache")
        if name == "readiness":
            s.add_argument("stories", nargs="+", help="story Linear ids")
            s.add_argument("--refresh", action="store_true", help="judge again even where the story text is unchanged since the last verdict")
            s.add_argument("--dry-run", action="store_true", help="write nothing to Linear")
            s.add_argument("--json", action="store_true", help="print the results as a JSON list")
        if name == "run":
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350")
            s.add_argument("--attempts", type=int, default=3)
            s.add_argument("--parallel", type=int, help="tasks at once (default: parallel in ~/.compose/config.json, else 3)")
            s.add_argument("--trunk", default=None, help="trunk branch the stack targets (default: the branch you are on); tasks are cloned from the branch you are on, whatever this says")
            s.add_argument("--no-stack", action="store_true", help="do not rebase the existing layers before dispatch or register passed branches with gh stack")
            s.add_argument("--redo", action="store_true", help="rebuild tasks whose passed branch still exists (otherwise they are kept)")
            s.add_argument("--unproven", action="store_true", help="run although `verify --prove` has not passed on the current e2e cases")
        if name == "review":
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350: each task's own change, against the layer it sits on")
            s.add_argument("--range", help="<base>..<tip>: a change that is not a task branch, such as a merged feature; --only then names the tasks whose brief and criteria it is judged against")
            s.add_argument("--dismiss", help="comma-separated ids of confirmed findings, design mismatches, acceptance rows or failed e2e cases (the `id` printed under each in the last verify or review) that are false, or `<story>:AC<n>` for a story criterion without a proof that counts as met: no review is run; each is kept with --reason, recorded on the ledger, and left out of every later review and verify")
            s.add_argument("--dismiss-node", help="with --only <task>: comma-separated ids of frames inside the task's Figma node that are not its to build (a page drawn as a backdrop): verify leaves each and everything under it out of the design comparison; kept with --reason like --dismiss")
            s.add_argument("--reason", help="with --dismiss or --dismiss-node: why the finding is false, kept with the dismissal")
        if name in ("run", "resume", "verify"):
            s.add_argument("--force", action="store_true", help="start although the Mac's battery is nearly empty, or (run, resume) the OpenRouter key's credit looks too low for the tasks that start at once")
        if name == "resume":
            s.add_argument("--parallel", type=int, help="tasks at once (default: parallel in ~/.compose/config.json, else the halted run's)")
        if name == "done":
            s.add_argument("--only", required=True, help="comma-separated task ids or ranges such as 338..350")
            s.add_argument("--note", required=True, help="why it was done by hand, e.g. 'provider out of credit'")
        if name == "top":
            s.add_argument("--detach", action="store_true")
        if name == "watch":
            s.add_argument("--now", action="store_true", help="print the current state as events and exit (session-start reconcile)")
            s.add_argument("--timeout", type=float, default=0, help="seconds to wait before exiting 2 with a timeout event and a state summary (default 0 = forever: a timeout is a wake-up with nothing to do, and a stall event already reports silence)")
            s.add_argument("--stall", type=float, default=None, help=f"seconds of silence with work pending before a stall event (default verify.json stall_seconds, else {fc_watch.STALL_SECONDS})")
            s.add_argument("--interval", type=float, default=fc_watch.WATCH_INTERVAL)
            s.add_argument("--settle", type=float, default=fc_watch.WATCH_SETTLE, help="seconds to gather the events of one burst into one wake (a question, a block, or a stall wakes at once; 0 = off)")
            s.add_argument("--takeover", action="store_true", help="watch from this session although another live engineering manager session drives the project (its teammates then report here)")
            s.add_argument("--attention", action="store_true", help="wake only for what needs attention (done, needs-user, blocked, tool-bug, a stall, payment, a crash, a sign-in screen); progress lines print in the same wake as the next one. The default for --from orchestrator")
            s.add_argument("--all", action="store_true", help="wake on every progress line too, even for --from orchestrator")
            s.add_argument("--from", dest="from_", help="only these teammates wake you (roles or agent names, comma-separated); the engineering manager passes orchestrator, its team lead's role, and gets it by default once a team lead exists")
        if name == "retro":
            s.add_argument("--task", metavar="NNN", help="print one task's newest retrospective in full")
            s.add_argument("--learnings", action="store_true", help="draft a trail learning from the project's retrospectives, in `trail note` shape, for the team lead to cut down and save")
            s.add_argument("--history", action="store_true", help="first-try and final pass rates over every task of this repository's run history (one project's with --project), by model, route, tier and outcome, then the verify runs")
        if name == "status":
            s.add_argument("--history", nargs="?", type=int, const=fc_history.SHOWN, metavar="N", help=f"the last N (default {fc_history.SHOWN}) lines of this repository's run history (runs, task results, verify rounds), kept outside the worktrees, instead of the board")
            s.add_argument("--digest", action="store_true", help="one line per project: tasks done, run, last verify and why it failed, questions waiting")
            s.add_argument("--all-repos", action="store_true", help="with --digest: also every project of the other repositories of the active workspace on this machine, so one message answers \"where are we\" for all of them")
        if name == "stack":
            s.add_argument("--trunk", default=None, help="default: the branch you are on")
            s.add_argument("--submit", action="store_true", help="also `gh stack submit --auto`: pushes the layers and opens a PR per layer as a GitHub stack")
            s.add_argument("--update", action="store_true", help="with --submit: push submitted layers that changed, with --force-with-lease on the PR head")
            s.add_argument("--fresh", action="store_true", help="with --submit: run every layer's checks even where one is already green on that layer's tree")
            s.add_argument("--overwrite", action="store_true", help="push over a layer head on GitHub that compose did not push (someone rebased it or committed on its PR), and skip the check that stops a stack over one")
            s.add_argument("--adopt", nargs="?", const="local", choices=["local", "origin"], help="layers were rebased by hand: move the task branches and the project branch onto them instead of building the layers again (`--adopt` takes the layer branches here, `--adopt origin` the heads of their PRs); the old tips are kept under refs/compose/adopted/")
        if name in ("reword", "land"):
            s.add_argument("--trunk", default=None, help="default: the branch you are on")
        if name == "reword":
            s.add_argument("--set", action="append", metavar="SHA=MESSAGE", help="the message a layer commit gets from now on; repeat for more")
            s.add_argument("--as-is", action="store_true", help="take the message even when it breaks the commit rules")
        if name == "land":
            s.add_argument("--yes", action="store_true", help="merge and push for real: only once the user has said to land this stack")
            s.add_argument("--policy", action="store_true", help="merge only if the `land` standing policy (verify.json, workspace or config) allows it: every PR's checks pass, every review thread is resolved, and its Risk Assessment is a level the policy names; acts without --yes")
            s.add_argument("--wait", action="store_true", help="with --policy: look every minute until the stack qualifies (up to 72 hours), then land it")
            s.add_argument("--method", choices=("squash", "merge", "rebase"), help="how each PR merges (default: land_method in verify.json, else squash)")
            s.add_argument("--timeout", type=float, default=30, help="minutes to wait on each PR's required checks (default 30)")
            s.add_argument("--found", help="what your check found that verify, review and Copilot missed, one line (default: ask on a terminal, else nothing)")
            s.add_argument("--kind", help="the kind of work of the stack for the trust log (default: from the changed files: docs, tests, ui, server, worker, config, code)")
        if name == "trust":
            s.add_argument("words", nargs="*", help='nothing: the report; found <PR> "<what>"; escape <PR> "<what>"')
            s.add_argument("--check", help="escape: the verify check that would have caught it")
        if name == "bench":
            s.add_argument("--models", default="pi:openrouter-fast/z-ai/glm-5.3-flash@preset/glm-5-3-flash-fast,pi:openrouter-fast/openai/gpt-oss-120b@preset/gpt-oss-120b-cerebras,claude",
                           help="comma-separated model ids: OpenCode ids, 'pi:<provider/model>' for the pi harness, 'claude' = Claude Code one-shot")
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350")
            s.add_argument("--runs", type=int, default=1, help="repeats per task per model")
            s.add_argument("--attempts", type=int, default=3)
            s.add_argument("--parallel", type=int, default=4)
            s.add_argument("--tests", action="store_true", help="measure test writers instead: each model writes each task's protected test")
            s.add_argument("--base", help="with --tests: the revision the protected tests are reset to and scored against")
        if name in ("groundwork", "architect", "explore", "planner", "buildercheck", "designer"):
            s.add_argument("--extra", help="project-specific notes appended to the brief; `-` reads them from stdin")
        if name in ("planner", "buildercheck"):
            s.add_argument("--issue", help="the ticket to plan or check (default: the project's feature)")
        if name == "designer":
            s.add_argument("--figma", help="the target Figma file's url or key: stored in linear.json before the brief prints")
        if name == "designcrews":
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350")
            s.add_argument("--print", dest="print_", action="store_true", help="print the briefs instead of starting builders")
            s.add_argument("--redo", action="store_true", help="with --only: reopen tasks finished by hand or passed, even In Review, for a new builder; their old result is kept as <id>.json.before-redo")
            s.add_argument("--ignore-waits", action="store_true", help="with --only: start the named tasks although their blockers are not In Review or Done (the hold reads the last sync)")
            s.add_argument("--max", type=int, help="most builders to start at once (default: design_concurrency in verify.json, else parallel in ~/.compose/config.json, else 3)")
            s.add_argument("--force", action="store_true", help="start the builders although the Mac's battery is nearly empty")
        if name == "architect":
            s.add_argument("--change", required=True, help="an open change of course, e.g. C2: its own page, asking only what the evidence questions; "
                                                          "shaping a feature is the engineering manager's brainstorm (sections/0b.md), not an architect")
        if name == "handtest":
            s.add_argument("--extra", help="notes for both teammates, such as the seeded user or a journey to start with; `-` reads them from stdin")
            s.add_argument("--print", dest="print_", action="store_true", help="print the two briefs instead of starting the teammates")
            s.add_argument("--force", action="store_true", help="start the teammates although the Mac's battery is nearly empty")
            s.add_argument("--verdict", metavar="STORY:ACn=met|unmet", help="record what the hand test saw of one `hand` criterion, at the commit that the hand test the frame is from started on, instead of starting the teammates; needs --seen and --frame")
            s.add_argument("--seen", help="with --verdict: what was seen, in one short line")
            s.add_argument("--frame", help="with --verdict: the screenshot file that shows it")
            s.add_argument("--by", default="qa", help="with --verdict: who judged it (default: qa)")
        if name == "testcrews":
            s.add_argument("--contract", help="default: .compose/<project>/results/contract.md")
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350")
            s.add_argument("--print", dest="print_", action="store_true", help="print the briefs instead of starting teammates")
            s.add_argument("--budget", type=int, help="test lines per task (default 60; a task's test_lines: wins)")
            s.add_argument("--collect", action="store_true", help="cherry-pick every test-writing teammate's commits onto the project branch in task order")
            s.add_argument("--redo", action="store_true", help="rewrite the tests of passed tasks too, for a re-plan that changed their briefs (as run --redo)")
            s.add_argument("--parallel", type=int, help="writers to start at once, Claude Code ones too (default: parallel in ~/.compose/config.json, and claude_parallel for Claude writers)")
            s.add_argument("--force", action="store_true", help="start the writers although the Mac's battery is nearly empty")
        if name == "triage":
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350 (default: every passed task)")
        if name == "reflect":
            s.add_argument("--evidence", help="what was found: the product owner's words, a report, a rejection reason; `-` reads stdin")
            s.add_argument("--dismiss", help="why the evidence so far needs no change of course (a false alarm, a task-sized fix): later screens skip it")
            s.add_argument("--against", action="append", help="a Linear line the evidence contradicts, quoted; repeatable")
        if name == "hold":
            s.add_argument("--only", help="comma-separated task ids or ranges such as 338..350 to hold")
            s.add_argument("--rests-on", dest="rests_on", help="comma-separated refs: an issue id, a tech doc title, a decision id (D3), or reflect; holds every unfinished task resting on them")
            s.add_argument("--reason", help="one line: why they wait")
            s.add_argument("--release", nargs="+", help="task ids, separated by commas or spaces, or all; with --reason, a task that waits on an outside blocker starts ahead of it")
        if name in ("away", "yolo"):
            s.add_argument("--push", action="store_true", help="permission, given in advance, to submit the project's verified stack")
            s.add_argument("--clear-words", action="store_true", help="empty the words, keeping since, push, and the decisions")
            s.add_argument("words", nargs="*", help="what pre-answers questions, verbatim; or `decided <q>: <a>`; or `digest`; or `off`")
        if name in ("decisions", "decide"):
            s.add_argument("--issue", help="the issue to read (default: the project's feature issue)")
        if name == "reconcile":
            s.add_argument("action", choices=("list", "check", "show", "apply", "notices"))
            s.add_argument("--file", help="check: the sheet of how every open ticket is sorted (outside the repo)")
            s.add_argument("--go", help="apply: the product owner's words, verbatim")
        if name == "waiting":
            s.add_argument("words", nargs="*", help="`no WAIT<n>`: answer a go item with no (needs --quote); nothing: print the list")
            s.add_argument("--footer", action="store_true", help="print the session footer (nothing unless an unseen item stops work)")
            s.add_argument("--all", action="store_true", help="print every item, not the first seven lines")
            s.add_argument("--quote", help="no: what the product owner said, verbatim")
        if name == "show":
            s.add_argument("what", choices=("run", "verify"), help="the last run or the last verify")
            s.add_argument("--line", action="store_true", help="print one summary line instead of the saved output")
        if name == "ack":
            s.add_argument("id", help="the waiting item, WAIT<n>")
        if name == "decide":
            s.add_argument("answers", nargs="*", help='a bare id ("Q3", "D2") confirms the line already recorded; the old "Q1: A" form still answers an open question')
            s.add_argument("--new", action="append", default=[], help="a decision, in a sentence: recorded as the issue's next D<n> under Decisions so far; repeat for more")
            s.add_argument("--closes", action="append", default=[], help="with exactly one --new: the open question it answers, e.g. Q3; the question leaves Not yet specified; repeat for more")
            s.add_argument("--drop", action="append", default=[], help="an open question that no longer applies: recorded as a D<n> line saying so, and it leaves Not yet specified; repeat for more")
            s.add_argument("--replaces", help="with exactly one --new: the live decision it replaces; the old line is struck through, (replaced by D<m>), or (C<n>) with --change")
            s.add_argument("--quote", action="append", help="the product owner's words, verbatim: the decision is recorded only with them; one per decision (--new, --drop, ...), in that order")
            s.add_argument("--retract", metavar="D<n>", help="take back the live decision that was recorded wrongly (a quote that was not the product owner's): it is struck through without its attribution; needs --reason")
            s.add_argument("--reason", help="with --retract: why the line is wrong, kept on the struck line")
            s.add_argument("--accept-all", action="store_true", help="record every open question's recommendation as its own unconfirmed D<n> line (decisions given win)")
            s.add_argument("--ruling", action="store_true", help="compose's own call on an easily reversible decision (SKILL.md: rule, do not stall): recorded without --quote, "
                           "tagged (compose ruling, unconfirmed, <date>); refused when the decision names a push, merge, land, deploy, delete, message sent, money, scope, new infrastructure, or the never-set")
            s.add_argument("--change", help="the open change of course these decisions belong to, e.g. C2: a --replaces line is struck through with (C2)")
        if name == "change":
            s.add_argument("action", choices=("start", "done", "undo", "keep", "part", "discard"))
            s.add_argument("id", nargs="?", help="undo: the change to undo, e.g. C2; keep|part|discard: the paused task id")
            s.add_argument("--why", help="start: one line, the reason for the change")
            s.add_argument("--files", help="part: comma-separated files of the paused work to keep")
        if name == "crew":
            s.add_argument("action", choices=("start", "list", "focus", "stop", "restart", "prompt", "read", "keys"))
            s.add_argument("text", nargs="?", help="prompt: the text to type into the teammate (`-` reads it from stdin); keys: the keys to press, e.g. esc")
            s.add_argument("--role", help="orchestrator (the team lead), architect, or a helper's job; the agent is named <slug>-<role>")
            s.add_argument("--agent", help="prompt, read, keys: any live agent of the host by its full name (an implementer `<slug>-NNN`, a test writer) instead of --role")
            s.add_argument("--lines", type=int, help="read: how many lines of the pane to print (default 60)")
            s.add_argument("--title", help="tab label, e.g. the ticket's title")
            s.add_argument("--brief", help="what to do; `-` reads it from stdin; a path to an existing file is read as the brief (never overwritten with less); restart: the fresh team lead's next job, after the handoff")
            s.add_argument("--force", action="store_true", help="stop: close it even though it has not reported done; start: start although the Mac's battery is nearly empty; restart: restart the team lead although work is in flight or its handoff is stale (never mid-turn); prompt: type into a Rex pane that reads as blocked but shows no dialog")
            s.add_argument("--context", action="store_true", help="restart: the team lead's context is full (the compactor passes this): replace it although work is in flight, refusing only mid-turn or on a stale handoff")
            s.add_argument("--cwd", help="start: run the session in its own new worktree of this repo (a plain folder: in it) instead of the project worktree")
            s.add_argument("--work-repo", help="start: work on its own new worktree of this repo from a session in the project worktree")
            s.add_argument("--model", help="start, restart: claude:<model-id>, or a name under models.crew (e.g. small); default models.crew[<role>], then models.crew.default")
            s.add_argument("--harness", help="start: the harness whose `harnesses` block picks the crew's models, when this session's own is not detected, as in Codex")
            s.add_argument("--takeover", action="store_true", help="start, stop: drive the project from this session although another live engineering manager session does (its teammates then report here)")
        if name == "models":
            s.add_argument("--probe", action="store_true")
        if name == "frame0":
            s.add_argument("action", choices=("up", "draw", "export", "save", "down", "pages", "move", "delete", "links", "lint"))
            s.add_argument("--file", help="draw: the JSON list of frame0 tool calls (default: stdin)")
            s.add_argument("--page", action="append", help="export | move | delete: a page by id, name, or the start of its name (repeatable; move keeps the order given)")
            s.add_argument("--out", help="export: the directory the PNG files go to (default .compose/<project>/exports)")
            s.add_argument("--after", help="move: put the pages right behind this page")
            s.add_argument("--first", action="store_true", help="move: put the pages first")
            s.add_argument("--empty", action="store_true", help="delete: every page without a shape; pages: only those")
            s.add_argument("--retarget", action="append", help="links: point every link to <old page or id> at <new page>, as old=new (repeatable)")
            s.add_argument("--drop-dangling", action="store_true", help="links: clear the links to pages that are gone")
            s.add_argument("--dry-run", action="store_true", help="move | delete | links: show the changes without making them")
        if name == "figma":
            s.add_argument("action", choices=("check", "tree", "judge", "match", "publish"))
            s.add_argument("--figma", help="check: the target Figma file's url or key, stored in linear.json; tree and match: read this file instead of the stored one (not stored)")
            s.add_argument("--plan", help="check: a plan tier the product owner names (starter, pro, org, enterprise): stores the limits compose's design flow depends on, as predicted")
            s.add_argument("--pages", help="check: pages per file the probe measured (a count or unlimited); with --modes and no --plan it sets the tier too")
            s.add_argument("--modes", help="check: modes per collection the probe measured (a count or unlimited); with --pages and no --plan it sets the tier too")
            s.add_argument("--need-pages", type=int, help="check: pages per file the design needs; BLOCKED when the plan allows fewer")
            s.add_argument("--need-modes", type=int, help="check: modes per collection the design needs (default 2, Light and Dark; 1 when a decision says light only); BLOCKED when the plan allows fewer")
            s.add_argument("--library", help="publish: the library file's url or key (stored after the first use)")
            s.add_argument("--keys", help="publish: comma-separated component keys the consumer file needs")
            s.add_argument("--withdraw", action="store_true", help="publish: withdraw the open ask (the product owner will not publish); the line reads none until a publish shows")
            s.add_argument("--only", help="judge: comma-separated design task ids; tree: one task id (a design task saves its gate tree and screens; any other task only names the file key); match: one code task id, whose figma_nodes: are measured")
            s.add_argument("--node", help="tree: comma-separated node ids to fetch through Framelink; match: the node ids to measure instead of the task's")
            s.add_argument("--page", help="match: the page to measure, a bp page id or a part of its url (default: the open page that shows most of the node's text)")
            s.add_argument("--root", help="match: a CSS selector of the element that holds the built node (default: the whole body)")
            s.add_argument("--depth", type=int, help="tree: how deep Framelink walks (default: all)")
            s.add_argument("--force", action="store_true", help="judge: judge a task whose result was accepted by hand, replacing that result; tree: replace the gate tree of a design task of another project")
            s.add_argument("--bindings", help="tree: a file (or - for stdin) with what the write script returned, appended to the tree")
            s.add_argument("--out", help="tree: the file to save the tree to (default .compose/<project>/results/figma/<nodes>.tree.txt for a read, results/NNN.tree.txt for a design task); with --only <design task> it leaves the task's gate files alone")
            s.add_argument("--screens", action="store_true", help="tree: also render the nodes next to the tree, in <out minus .tree.txt>.screens (a design task's gate tree always does)")
        if name == "report":
            s.add_argument("--as", dest="as_", required=True, help="your agent name, <slug>-<role>")
            s.add_argument("state", help="working | needs-user | blocked | done | tool-bug | contradiction")
            s.add_argument("message", nargs="+")
        if name == "tool-bug":
            s.add_argument("action", choices=("file",), help="file: post the report as an issue")
            ex = s.add_mutually_exclusive_group()
            ex.add_argument("--comment", type=int, help="comment on issue N instead of searching the open issues")
            ex.add_argument("--new", action="store_true", help="open a new issue instead of searching the open issues")
            s.add_argument("--approved", action="store_true", help="post although this machine is not the maintainer's")
            s.add_argument("--body", help="file: the file holding the raw report")
            s.add_argument("--entry", help="the `at` of the tool-bugs.jsonl entry the posted URL is recorded on")
        if name == "workspace":
            s.add_argument("name", nargs="?", help="workspace to make active, or add | key | remove | connect | disconnect (connect signs in to OpenRouter in the browser, or with --linear to Linear; disconnect ends that, or removes a stored key)")
            s.add_argument("target", nargs="?", help="the workspace add, key, remove, connect, or disconnect acts on")
            g = s.add_mutually_exclusive_group()
            g.add_argument("--linear", action="store_true", help="key: store the workspace's Linear API key (stdin) instead of OpenRouter's; connect, disconnect: Linear's sign-in or key; without it OpenRouter's")
            g.add_argument("--provider", metavar="NAME", help="key: store the key (stdin) of a provider declared in the config")
        if name == "browser":
            s.add_argument("machine", nargs="?", help="list | off | a machine to set up and make the browser host (a tailnet name, a host name, or user@host)")
            s.add_argument("--install", action="store_true", help="download Chromium onto that machine when it has none")
            s.add_argument("--mark", metavar="HOST", help="Internal, bp calls it: show on this pane that its hand-test browser is open on HOST, and print the pane's id")
            s.add_argument("--unmark", metavar="PANE", help="Internal, bp calls it: take that mark off PANE (by hand: a mark left behind by a session that was never killed)")
        if name == "update":
            s.add_argument("--force", action="store_true", help="update although a run or verify is live on this machine")
        if name == "clean":
            s.add_argument("--force", action="store_true", help="with --project: clean it although teammates are still working")
            s.add_argument("--abandon", action="store_true", help="with --project: remove an unmerged project (worktree, branches, herdr space) after listing what goes and what stays; Linear and pushed branches are untouched")
            s.add_argument("--dry-run", action="store_true", help="with --abandon: list what it would remove and what it keeps, remove nothing")
            s.add_argument("--delete-remote", action="store_true", help="also delete merged layer branches on the remote (a push; without it clean only names them)")
            s.add_argument("--delete-unmerged", action="store_true", help="also delete task branches not merged into HEAD (layers a reviewer has not merged yet)")
        if name == "verify":
            s.add_argument("--skip-e2e", action="store_true")
            s.add_argument("--skip-review", action="store_true")
            s.add_argument("--full-review", action="store_true", help="review the whole stack, not only what changed since the last reviewed tip")
            s.add_argument("--fresh", action="store_true", help="run every check even where it is already green on these very files")
            s.add_argument("--prove", action="store_true", help="before `run`: every e2e case against the project's base must fail because the feature is missing, never because of the environment")
            s.add_argument("--only", help="with --prove, after a re-plan: comma-separated ids of the tasks to redo; the cases run on the stack below the first of them")
            s.add_argument("--review-only", action="store_true", help="right after `run`: only the diff review and the acceptance questions, no checks, e2e, or fixes")
            s.add_argument("--prototype", action="store_true", help="after `run`: capture each verify.json `prototype` screen of the built app into results/prototype.md to compare with its reference")
            s.add_argument("--parallel", type=int, help="how many tasks, layers, e2e shards and fixers verify works on at once (default: verify_parallel in verify.json, else in ~/.compose/config.json, else its parallel, else 6)")
            s.add_argument("--fix", type=int, default=2, help="auto-fix rounds with the fast model before escalating (0 = report only)")
    fc_accounts.add_command(sub, fc_choice.remove_account, fc_links.trust_signed_in)
    fc_choice.add_command(sub, fc_machines.chosen)
    if len(sys.argv) == 1:
        fc_fleet.attach()
        ap.print_help(sys.stderr)
        sys.exit(2)
    a, extra = ap.parse_known_args()
    if a.cmd == "fleet":  # everything below reads one repo from `a.repo`
        a.repos = list(dict.fromkeys(a.repo or ["."]))
        a.repo = a.repos[0]
    if a.cmd == "verify" and (a.prove or a.prototype):  # their own flows, with their own reports
        a.fn = fc_prove.cmd_prove if a.prove else fc_prove.cmd_prototype
    if extra and a.cmd in ("away", "yolo"):
        a.words += extra  # `yolo decided --project x "<q>: <a>"`: words after the flags are still words
    elif extra and a.cmd == "key":
        a.kind += extra  # refused by cmd_key, which does not repeat them
    elif extra:
        sub.choices[a.cmd].error(f"unrecognized arguments: {' '.join(extra)}")
    if a.cmd == "tool-bug" and not a.body:
        sub.choices[a.cmd].error("tool-bug file needs --body")
    quiet = a.cmd in fc_manager.HOOKS or a.cmd == "fleet"  # a hook never fails its session, and fleet starts no agent: a damaged managers.json stops neither
    fc_choice.begin()
    fc_choice.for_command(a, quiet)  # before a program's folder is read or a process starts
    fc_config.refuse_scratch(a.cmd, getattr(a, "action", None))  # before run, verify, or resume detaches and logs
    if a.cmd in fc_recover.CMDS:  # a result file lost in a move is rebuilt from the task branches and Linear, before anything reads it
        fc_recover.restore_cli(a)
    if a.cmd in ("run", "resume"):
        fc_buildgo.require(a)  # no implementer starts without the product owner's go to build (or away, yolo, night, or the factory)
    if a.cmd in DETACHED or a.cmd == "stack":  # a typo in verify.json `evidence` stops here, in the terminal, not in a detached log
        try:
            here = fc_core.project_dir(argparse.Namespace(repo=a.repo, project=getattr(a, "project", None)))
        except SystemExit:  # no such project, or none named: the command says so itself
            here = None
        if here is not None:
            fc_config.project_evidence(here)
    if a.cmd in DETACHED:
        fc_proc.restore_sigint()  # the long commands are stopped with a SIGINT, even when whoever started them ignored it
    detached = os.environ.pop("COMPOSE_DETACHED", None)  # the marker is for this process alone: a compose run by anything it starts must detach on its own
    if fc_detach.detaches(a.cmd, detached, lambda: fc_run.joins_live_run(a)):  # it only queues its tasks on the live run: nothing to outlive the terminal
        return detach(a)
    if a.cmd in DETACHED:  # the work itself: from here `compose update` on this machine waits for it, and the project runs on the version it pinned
        ns = argparse.Namespace(repo=a.repo, project=a.project)
        proj = fc_core.project_dir(ns)
        fc_update.hold(a.cmd, proj.name, ns.repo)
        fc_pin.pin(proj, ns.repo)
    if a.fn not in (fc_access.cmd_access, fc_accounts.cmd_account, fc_choice.cmd_manager, fc_config.cmd_workspace, fc_key.cmd_key, fc_hooks.cmd_guard, fc_rewake.cmd_rewake, fc_hooks.cmd_skillcheck):  # the hooks run in every session: no config, no output
        report = a.cmd == "doctor" and a.json  # for the app's setup screen
        read_only = getattr(a, "dry_run", False) or report
        ws = fc_config.apply_config(move=not read_only, harness=getattr(a, "harness", None), report=report, keyless=getattr(a, "no_keys", False))  # "default" when no workspace is chosen
        fc_choice.for_command(a, quiet)  # again: the config's `env` may name another account's folder or token
        sys.stdout, sys.stderr = fc_core.Scrubbed(sys.stdout), fc_core.Scrubbed(sys.stderr)
        if a.cmd in ("run", "verify", "review", "bench", "resume"):  # the commands that spend; `watch` output stays one line
            fc_core.say(f"workspace {ws}")
    elif a.fn in (fc_config.cmd_workspace, fc_key.cmd_key):  # they mend the keys apply_config stops at
        fc_auth.refuse_damaged(fc_config.CONFIG_PATH)
    report_only = a.cmd == "doctor" and a.json  # no crew env to restore, and finding it asks git with no time limit
    if not report_only and fc_core.session_id() and not os.environ.get("COMPOSE_ROLE") and hasattr(a, "repo"):  # a restored teammate pane has lost its env: no role looks like an engineering manager
        fc_hooks.restore_command_env(a, quiet)
        fc_manager.note_conversation(a.cmd, a.repo)
    try:
        a.fn(a)
    except KeyboardInterrupt:
        sys.exit(fc_detach.interrupted(a.cmd))  # what the command started in groups of their own goes with it

if __name__ == "__main__":
    main()
