"""The hand test of the stack top: `compose handtest` starts its driver and its QA on the `hand` criteria that still need one
(fc_proof.hand_todo), and `--verdict` records what the QA judged in the evidence ledger, where fc_proof reads it back."""
import argparse, json, re, sys, time
from pathlib import Path

import fc_ac, fc_core, fc_crew, fc_herdr, fc_layers, fc_ledger, fc_linear, fc_proof, fc_routerec, fc_tasks, fc_where

HANDTEST_DRIVER_BRIEF = """You are hand-test driver for project {slug}: you use the built feature the way a real user would, in a browser, while QA teammate {qa} watches your screen and this pane, judges what it sees, and sends you edge cases to try.
Feature issue: {feature} on Linear. Read it and {stories} first: `compose linear get {feature} --body`, `compose linear list --parent {feature}`, `compose linear get <story> --body`.
{todo}1. Build: `compose top --repo {wt} --project {slug}` checks out the stack top and prints where. Start the app there as `e2e_setup` in {verify} starts it, on free ports of your own, and keep it running until you report done.
2. Browser: `export BP_PORT={port}` in every shell (QA records that port), then `bp launch <app url>` (an extension: `--ext <its build>`; section 6a of the compose skill, and your instructions on headless or headed). Run `bp help` once.
3. Walk {journeys} as a user: read what the page says, click, type. Before each action add one line to {steps}: `HH:MM:SS <what you do> -> <what you expect>`; after it, one line with what happened. Take a `bp shot` at each step that matters into {run}/shots/ with an index.md line each.
4. QA prompts reach this pane as `qa: ...`. Try each edge case, or answer the question, at once, log it in {steps} like a journey step, then go on.
5. You change no code and write no file outside {run}. Never submit a real form with side effects (a payment, a sign-up, a message). A bug you see: one line `BUG <what>` in {steps}, then carry on; QA keeps the findings.
6. When every journey and every QA request is done, write `DONE` as the last line of {steps} and wait in this pane: QA may ask for more. Only when QA sends `qa: finished`, run `bp kill`, stop what you started, and report `done "<journeys walked, one line>"`.
"""

HANDTEST_QA_BRIEF = """You are hand-test QA for project {slug}: a QA engineer watching driver teammate {driver} use the built feature in a browser. You never act in the browser; you watch, judge, and push the driver toward edge cases.
Feature issue: {feature} on Linear. Before the driver starts, read it and {stories} (`compose linear get {feature} --body`, `compose linear list --parent {feature}`, `compose linear get <story> --body`) and list every {listed}criterion in {findings} under `## Acceptance criteria` as `- [ ] <story> <criterion>`.
{todo}Watch both channels the whole time:
- The screen: once `BP_PORT={port} bp list` answers, run `BP_PORT={port} bp record "" {run}/frames --interval 1000` in the background: a screenshot on every change in every tab, tabs the driver opens later too, a line each in {run}/frames/index.md naming the tab and its url. Open every new frame yourself and look at it. Never run a bp command that works in a tab (snap, text, form, shot, click, eval and the rest): each brings its tab to the front and fights the driver. `record` only watches.
- The driver: {steps} (what it did, what it expected, what happened) and its pane, `compose crew read --project {slug} --role handtest --lines 80`.
Judge like a QA engineer, the UX and not the pixels:
- each {listed}acceptance criterion: met, not met, or not reached, with the frame that shows it;
- bugs: errors, broken or overlapping layout, wrong or missing words, missing art, long empty scroll areas, dead or slow controls, a screen that disagrees with what the driver did or expected;
- inconsistencies: between screens, and between the app and the stories' words.
{record}Push: once a journey's happy path is walked, send one edge case at a time with `compose crew prompt --project {slug} --role handtest "qa: <what to try>"` and wait for its result in {steps} before the next. Pick the ones a user hits: empty, very long and invalid input, double click, back and reload mid-flow, a narrow viewport, a repeated action, a state the criteria do not mention. Also send a question when a step's result is unclear from the frames.
Write each finding in {findings} under `## Findings` as it appears: `- <blocking|minor> <bug|criterion|ux|inconsistency>: <what>; steps: <how to reproduce>; frame <file>`.
Change no code and no file outside {run}.
Finish when every criterion is judged or noted in {findings} as not reached, and the driver wrote `DONE` after your last request: end your `bp record`, send `qa: finished`, and report `done "<n> findings, <the blocking ones in a line>; {findings}"`.
"""

# The words of the briefs that depend on the list: walk and judge only the listed criteria, or every story's when no story can be judged (no labels, or tasks with no `covers:`).
LISTED = {"stories": "the stories listed below", "journeys": "the journeys of the listed stories only,", "listed": "listed "}
EVERY = {"stories": "each story's acceptance criteria", "journeys": "every story's journey", "listed": "", "todo": "", "record": ""}
RECORD = """Record the verdict of each listed criterion as soon as it is judged, with the frame that shows it: `compose handtest --project {slug} --verdict <story>:AC<n>=met --seen "<what was seen, under 100 characters>" --frame {run}/frames/<file>`, or `=unmet` when it is not met. The frame is the file in {run}: the verdict counts for the build this run started on. A criterion not reached gets no verdict: say so in {findings}. A later verdict replaces the one before.
"""


def tested_commit(proj, frame):
    """The commit the hand test that `frame` is from started on (its run folder's `top`); "" for a frame from anywhere else: what a person
    saw is today's build, not the one an older hand test stood on."""
    runs, frame = (proj / "results" / "handtest").resolve(), frame.resolve()
    mine = [t for t in runs.glob("*/top") if frame.is_relative_to(t.parent)]
    return mine[0].read_text().strip() if mine else ""


def verdict(repo, proj, sid, n, met, seen, frame, by):
    """Record on story `sid` that the hand test saw its criterion `AC<n>` met or not, at the commit that test started on (else the stack top), and
    refresh results/proof.json for today's top. The verdict that clears the story's last unproven criterion rolls it up. The ledger event."""
    if not frame.is_file():
        sys.exit(f"handtest: no frame file {frame}; pass --frame the screenshot that shows it")
    story = (fc_tasks.linear_cache(proj).get("issues") or {}).get(sid)
    if not story:
        sys.exit(f"handtest: no story {sid} in the last sync; check the id, or run compose sync")
    desc = story.get("description") or ""
    labels, text = fc_routerec.story_proofs(desc), dict(fc_ac.numbered(desc)).get(n)
    if labels is None:
        sys.exit(f"handtest: {sid} has no ## Proof labels; run compose route first")
    if text is None:
        sys.exit(f"handtest: {sid} has no criterion AC{n}; it has {', '.join(f'AC{i}' for i, _ in fc_ac.numbered(desc))}")
    if labels.get(n) != "hand":
        sys.exit(f"handtest: {sid} AC{n} is labelled auto: the checks prove it; write what you saw in findings.md" if n in labels else
                 f"handtest: {sid} AC{n} is not labelled; run compose route first")
    top = fc_layers.stack_top(repo, proj)
    room = max(0, fc_ledger.DETAIL - len(f"{by}: ; frame {frame.name}"))  # the ledger cuts the end, where the frame's name is
    seen = " ".join(fc_core.scrub(seen).split())[:room]  # scrubbed before the cut, as the ledger does: half a secret is not recognized
    ev = fc_ledger.event("", tested_commit(proj, frame) or top, [], [fc_ledger.story_criterion_id(sid, n, text)], "hand", "handtest", "pass" if met else "fail", None,
                         f"{by}: {seen}; frame {frame.name}")
    if not fc_ledger.record(proj, sid, [ev]):
        sys.exit(f"handtest: the verdict on {sid} AC{n} was not saved; free the disk and run it again")
    if not any(r["story"] == sid for r in fc_proof.refresh(repo, proj, top)):
        last = fc_ac.read(proj / "results" / "verify.json")
        fc_linear.linear_reconcile(proj, verified=last.get("passed") is True and last.get("head") == top)  # the feature too, when a full verify passed at this top
    return ev


def record_verdict(a, proj):
    """`--verdict <story>:AC<n>=met|unmet` with its --seen and --frame."""
    m = re.fullmatch(r"([^\s:]+):AC(\d+)=(met|unmet)", a.verdict)
    if not m:
        sys.exit(f"handtest: --verdict {a.verdict!r} is not <story>:AC<n>=met or <story>:AC<n>=unmet")
    for flag in ("seen", "frame"):
        if not getattr(a, flag):
            sys.exit(f"handtest: --verdict needs --{flag}")
    ev = verdict(Path(a.repo), proj, m[1], int(m[2]), m[3] == "met", a.seen, Path(a.frame).expanduser(), a.by)
    print(f"{m[1]} AC{m[2]} {m[3]} at {ev['commit_sha'][:7]}")


def todo_text(todo):
    """The brief's list of `hand_todo`'s criteria, by story."""
    out, last = ["The criteria this hand test has to see, by story:"], None
    for r in todo:
        if r["story"] != last:
            out.append(last := r["story"])
        out.append("- " + (r["text"] if r["text"].startswith(r["ac"]) else f"{r['ac']}: {r['text']}"))
    return "\n".join(out) + "\n"


def cmd_handtest(a):
    """Start the hand test of the stack top as two teammates: `handtest` drives the browser the way a user would, `handtest-qa` watches its
    screen and pane, records a verdict per criterion, writes the findings, and sends it edge cases. Both share one BP_PORT and one run folder
    under results/handtest/. They get the unproven `hand` criteria, and with none nothing starts; a project where no story can be judged
    (none is labelled, or the labelled ones' tasks have no `covers:`) gets every story's criteria. `--print` shows the briefs and starts nothing. `--verdict` records one verdict instead."""
    proj = fc_core.project_dir(a)
    if a.verdict is not None:
        return record_verdict(a, proj)
    wt, repo = fc_herdr.project_worktree(proj), Path(a.repo)
    words, top = EVERY, fc_layers.stack_top(repo, proj)
    stories = fc_ac.stories(fc_tasks.linear_cache(proj).get("issues") or {})
    labelled = lambda s: fc_routerec.story_proofs(s["description"]) is not None
    bare = [s for _, s, _ in stories if not labelled(s)]
    loose = [s for _, s, kids in stories if labelled(s) and not fc_ac.checked(fc_ac.trace(s["description"], kids)[1])]  # no task of it has `covers:`: started the old way, like a story with no labels
    for line in fc_proof.blind_lines(*(sum(s.get("status") != "Done" for s in found) for found in (bare, loose))):
        print(line)
    if len(bare) + len(loose) < len(stories):
        todo = fc_proof.hand_todo(repo, proj, top)
        if not todo:
            return print(f"no hand criterion is unproven at {top[:7]}")
        words = {**LISTED, "todo": todo_text(todo), "record": RECORD}
    extra = sys.stdin.read() if a.extra == "-" else (a.extra or "")
    feature = (json.loads((proj / "linear.json").read_text()) if (proj / "linear.json").exists() else {}).get("feature", "<feature id>")
    run = proj / "results" / "handtest" / time.strftime("%Y%m%d-%H%M%S")
    f = dict(slug=proj.name, wt=wt, feature=feature, port=fc_core.free_port(), run=run, steps=run / "steps.md", findings=run / "findings.md",
             verify=proj / "verify.json", driver=fc_herdr.agent_name(proj.name, "handtest"), qa=fc_herdr.agent_name(proj.name, "handtest-qa"))
    f.update({k: v.format(**f) if k == "record" else v for k, v in words.items()})  # the list holds a story's own words, braces and all
    note = f"\nProject notes from the team lead:\n{extra.strip()}\n" if extra.strip() else ""
    briefs = {"handtest-qa": HANDTEST_QA_BRIEF.format(**f) + note, "handtest": HANDTEST_DRIVER_BRIEF.format(**f) + note}  # QA first: it reads the criteria while the driver boots the app
    if a.print_:
        return print("\n".join(f"===== {role}\n{brief}" for role, brief in briefs.items()))
    if bad := fc_where.hand_test_problem(proj): sys.exit(bad)  # bp would refuse every launch: stop before two teammates start on it
    run.mkdir(parents=True, exist_ok=True)
    (run / "top").write_text(top)  # before the start: a teammate that waits at a dialog ends this command, and the hand test still goes on
    try:
        for role, brief in briefs.items():
            fc_crew.cmd_crew(argparse.Namespace(repo=a.repo, project=proj.name, action="start", role=role, title=role.replace("-", " "), brief=brief,
                                                force=getattr(a, "force", False), model=None))
    except SystemExit:  # a refused start leaves no record of its teammate (fc_crew.crew_unstart), one that waits at a dialog does
        if not all(fc_crew.crew_record(proj, f[k]) for k in ("qa", "driver")) and [p.name for p in run.iterdir()] == ["top"]:
            (run / "top").unlink()  # nobody tested this top: no run folder is left to say one did
            run.rmdir()
        raise
    print(f"hand test started: {f['driver']} drives, {f['qa']} watches; findings land in {f['findings']}")
