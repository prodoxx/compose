"""The decisions of a verify fix round: whether the checkout moved under it, which files a round reverts or may commit, which
confirmed findings it cannot land (a lower layer owns their file), how its findings are dealt to fixers that work side by side, and
one fixer's prompt and turn. Imports only lower modules."""
import os, time
from pathlib import Path
import fc_core, fc_config, fc_tasks, fc_worktree, fc_claude, fc_models, fc_implement, fc_review, fc_fanout

def checkout_moved(stood_on, now):
    """Whether the branch the stages ran on is not the one verify started on: a fix commit stays on its branch, only a checkout moves it ("" is a detached HEAD)."""
    return now != stood_on

def void_message(repo, stood_on, now):
    """The line verify ends with when the checkout moved during a stage: nothing verified, nothing recorded."""
    return (f"verify VOID  nothing verified or recorded: {repo} stood on {stood_on or 'a detached HEAD'} when the stages started and stands on "
            f"{now or 'a detached HEAD'} now, so something else checked a branch out there during the run (compose stack, top, a hand checkout) "
            "and the stages judged that code, not the stack top; run verify again")

def unwired(files):
    """The sorted files without blanks and without the agent wiring (fc_worktree.WIRING): trail's and graft's hooks rewrite it, so a fix never commits or reverts it."""
    return sorted(set(files) - {"", *fc_worktree.WIRING})

def revert_plan(fixed, added):
    """(files to check out from HEAD, files to delete) when a fix round is rejected: what the fix changed and HEAD has, and what it added."""
    return sorted(set(fixed) - set(added)), sorted(set(added) & set(fixed))

def fix_strays(touched, allowed, named=()):
    """Files a verify fix round may not touch. A fixer gets the same scope as the tasks: only files the stack already
    changes. With no stack diff (verify on a plain checkout) it is free except for lockfiles, which a fixer only rewrites
    when it is working around a broken environment, not fixing a finding. A lockfile a task names in `files:` is part of the work."""
    return [f for f in touched if f not in allowed and f not in named] if allowed else [f for f in touched if Path(f).name in fc_worktree.LOCKFILES and f not in named]

def wrong_layer(tasks, files, top):
    """The files of a fix that belong to another layer: some task's `files:` lists them and the top task's does not.
    A fix commits on the top layer, so it may change only what that layer owns (or what no task names)."""
    code = fc_tasks.code_tasks(tasks)
    owners = {f: sorted(t["id"] for t in code if f in t["files"]) for f in files}
    return {f: o for f, o in owners.items() if o and top not in o} if top else {}

def top_task(main, proj):
    """The id of the stack's top task, None without a stack."""
    order = fc_worktree.stack_order(main, proj)
    return order[-1].removeprefix(fc_worktree.task_prefix(main, proj)) if order else None

def held_findings(main, proj, confirmed):
    """[(finding, owner task ids, top task id)] for the confirmed review findings no fix round can land: each names a file a lower layer's
    task lists and the top task does not (wrong_layer), and a fix commits on the top layer, so the round would only be reverted. They go to the team
    lead: dismiss the finding when it is false, else cut a top task."""
    top = top_task(main, proj) if confirmed else None
    if not top:
        return []
    tasks, out = fc_tasks.built_tasks(proj), []
    for i in confirmed:
        foreign = wrong_layer(tasks, [str(i.get("file") or "").removeprefix("./")], top)
        if foreign:
            out.append((i, sorted({x for o in foreign.values() for x in o}), top))
    return out

def cut_top_task(foreign, top):
    """What to do about a fix that belongs to a lower layer: only a task above the stack can change those files."""
    return f"cut a new top task (id above {top}) whose files: lists {', '.join(sorted(foreign))}, run it, then verify again"


class Finding(str):
    """One finding of a verify round: its text, as a fixer reads it, that also knows what it is about. `kind` is the stage it came
    from (review, acceptance, check, e2e, design; "" when the stage did not say), `file` the file it names, `task` the task it
    names, and `ref` the report item behind it (the review finding, the check's or the case's record)."""
    def __new__(cls, text, kind="", file="", task="", ref=None):
        s = super().__new__(cls, text)
        s.kind, s.file, s.task, s.ref = kind, str(file or "").removeprefix("./"), task, ref
        return s

class Found(str):
    """A round's findings as one text, the form verify always passed around, that keeps the findings apart in `parts`."""
    parts = ()

def found(parts):
    """The round's findings joined into one text (blank line between two), each still its own entry of `.parts`."""
    s = Found("\n\n".join(parts))
    s.parts = list(parts)
    return s

def fix_groups(parts, tasks):
    """The findings dealt to fixers: [(name, [finding, ...])], in the order each group's first finding came. A review or acceptance
    finding goes with the others of the task that owns its file (`files:`), else with the others on the same file; failed checks
    are one group, failed e2e cases one, design mismatches one: several of those mostly share one cause, and two fixers on one
    cause fix it twice. A finding whose stage did not say what it is (a plain text) goes in `findings`, so a round of only those is
    one fixer, as before."""
    code, groups = fc_tasks.code_tasks(tasks), {}
    for p in parts:
        kind, f = getattr(p, "kind", ""), getattr(p, "file", "")
        if kind in ("review", "acceptance"):
            owner = getattr(p, "task", "") or next((t["id"] for t in code if f and f in t["files"]), "")
            name = f"task {owner}" if owner else f"file {f}" if f else kind
        else:
            name = {"check": "checks", "": "findings"}.get(kind, kind)
        groups.setdefault(name, []).append(p)
    return list(groups.items())

def group_report(report, group):
    """The part of the round's report one group's fix must answer (fc_verify.fix_answers): its own review findings, and the failed
    checks, e2e cases, design mismatches or acceptance criteria only when the group holds those. A group with a finding of no kind gets the whole report."""
    kinds = {getattr(p, "kind", "") for p in group}
    if "" in kinds:
        return report
    out = {"review": {"confirmed": [p.ref for p in group if p.kind == "review" and p.ref is not None]}}
    out.update({k: report[k] for k, kind in (("checks", "check"), ("scoped", "check"), ("e2e", "e2e"), ("design", "design"), ("acceptance", "acceptance"), ("story_acceptance", "acceptance")) if kind in kinds and k in report})
    return out

def fix_diff(place, files):
    """The zero-context diff of `files` against HEAD in `place`."""
    return fc_core.sh(["git", "--literal-pathspecs", "diff", "-U0", "HEAD", "--", *files], place, check=False).stdout

def changed_lines(diff):
    """{file: {"added": lines, "removed": lines}} of a zero-context diff: each line's words joined by one space, lines under 8 characters
    left out (a brace, a blank, `return` say nothing about what a fix did)."""
    out, cur = {}, None
    for l in diff.splitlines():
        if l.startswith("+++ "):
            cur = out.setdefault(l[4:].removeprefix("b/"), {"added": set(), "removed": set()})
        elif cur is not None and l[:1] in "+-" and not l.startswith("--- ") and len(text := " ".join(l[1:].split())) >= 8:
            cur["added" if l[0] == "+" else "removed"].add(text)
    return out

def remember(made, diff):
    """Adds the lines a committed fix round changed to `made`: what the next rounds are told, and may not put back."""
    for f, c in changed_lines(diff).items():
        m = made.setdefault(f, {"added": set(), "removed": set()})
        m["added"] |= c["added"]
        m["removed"] |= c["removed"]

def undone(diff, made):
    """["file: line", ...] for each line this diff puts back that an earlier committed round removed. Only that way round: a round that
    changes a line an earlier round added is refining it, while one that restores a removed line starts the commit, revert, commit loop."""
    return [f"{f}: {l}" for f, c in changed_lines(diff).items() for l in sorted(c["added"] & made.get(f, {}).get("removed", set()))]

def earlier_note(made):
    """What a fixer is told of the earlier committed rounds: the lines each removed and added, so it does not undo them."""
    lines = [f"- {f}: removed `{l[:120]}`" for f, m in sorted(made.items()) for l in sorted(m["removed"])]
    lines += [f"- {f}: added `{l[:120]}`" for f, m in sorted(made.items()) for l in sorted(m["added"])]
    return "\n".join(lines)[:OTHERS_CHARS]

def how(name, message, files, finding):
    """What a committed fix is on record as (#568): {group, how (the commit's message: the mechanism the fix uses), files, for (the first line of the finding it answers)}. A round's summary names
    how each bug was fixed, so a change of approach shows in the report and not only the symptom it cured."""
    return {"group": name, "how": message, "files": list(files), "for": (str(finding).strip().splitlines() or [""])[0][:160]}

def how_line(h):
    """The `fix    how` line of one committed fix."""
    return f"fix    how   {'[' + h['group'] + '] ' if h['group'] else ''}{h['how']}  ({', '.join(h['files'][:4])})  for: {h['for']}"

OTHERS_CHARS = 3000  # of the other fixers' findings a fixer is shown: the first line of each

def others_note(groups, name):
    """What a fixer is told about the fixers beside it: the first line of each finding the others hold, so it leaves those alone."""
    lines = [f"- ({n}) {str(p).strip().splitlines()[0][:200]}" for n, g in groups if n != name for p in g if str(p).strip()]
    return "\n".join(lines)[:OTHERS_CHARS]

def last_resort(cfg):
    """The model that takes a fix round only once the fixers are stuck: verify.json `fix_last_resort` (false turns it off for the
    project), else the config's `models.fix_last_resort` (Fable unless it says otherwise); None when there is none."""
    return (cfg["fix_last_resort"] or None) if "fix_last_resort" in cfg else fc_config.FIX_LAST_RESORT

def stuck_after(cfg):
    """Seconds after the first fix round began at which the fixers count as stuck: `fix_stuck_minutes` in verify.json, else in the config."""
    return 60 * cfg.get("fix_stuck_minutes", fc_config.FIX_STUCK_MINUTES)

def fix_model(cfg, rnd, stuck=False):
    """The model of fix round `rnd` (0 is the first). Every round is verify.json `fix_model`, else the config's `models.fix`, else
    Opus (fc_config.FIX_MODEL): a weak fix costs a whole round of every stage. Once the fixers are `stuck` (stuck_after has passed, or
    the rounds are spent and verify still fails) the round is the last resort's (last_resort), and never before. A session of
    another harness, with no model named, starts on the implementer's fallback and moves one step up each round, as it did."""
    if stuck and last_resort(cfg):
        return last_resort(cfg)
    if model := cfg.get("fix_model") or os.environ.get("COMPOSE_FIX_MODEL") or fc_config.FIX_MODEL:
        return model
    model = fc_models.fallback_for(fc_config.DEFAULT_MODEL) or fc_config.DEFAULT_MODEL
    for _ in range(rnd):
        model = fc_models.fallback_for(model) or model
    return model

def fixers_at_once(model, groups, places):
    """How many fixers run at once: no more than the groups, the places to stand, verify's width, or (Claude Code fixers) `claude_parallel`."""
    return max(1, min(groups, places, fc_fanout.WIDTH, fc_config.CLAUDE_PARALLEL if fc_claude.is_claude(model) else groups))

def fix_prompt(root, text, protected, context="", pack="", others="", earlier=""):
    """A fixer's whole prompt: where it works, the findings that are its own, beside other fixers what is theirs, and what earlier rounds changed."""
    return (f"REPOSITORY ROOT: {root}\nEvery edit must be under that root.\n\n" +
            (f"CONTEXT PACK from trail (exact file:line). Use it instead of exploring.\n{pack}\n\n" if pack else "") +
            "Verification of this repository failed. Fix ONLY the findings below with the smallest change. "
            f"Do not edit these files: {', '.join(protected) or 'none'}. Do not weaken or delete tests. "
            "Keep behavior the tests already cover. Keep the code simple; do not restructure; " + fc_review.SIMPLICITY_BAR.replace("no hardening.", "no hardening beyond the findings.") + " "
            + (f"DESIGN CONTEXT (authoritative; never contradict it): {context} " if context else "") +
            "Fix the app for a real user, never for the test harness: do not add labels, text, attributes, or "
            "shortcuts aimed at the test bot or the e2e script; if a finding is the harness's fault, change nothing. "
            "Do not run tests or checks: after your turn verify runs the tests of what you changed, and every check once the rest passes. Do not explain, just edit; your whole reply is one line, "
            "a plain description of how you fixed it, the mechanism you used (like 'Save submissions in one transaction', 'Ask the model for each field instead of matching its label'), never about this process."
            + ("\n\nOTHER FIXERS work beside you, each in a copy of its own, on the findings listed here. They are not yours: do not fix them, "
               "and when one of them is the cause of yours, change nothing.\n" + others if others else "")
            + ("\n\nEARLIER FIX ROUNDS of this verify already committed these lines. Never put back a removed line: if a finding "
               "needs that, change nothing (a task criterion and a finding disagree, and the team lead decides).\n" + earlier if earlier else "")
            + "\n\nFINDINGS:\n" + text[:30000])

def fixer_turn(root, model, prompt, say):
    """One fixer's turn in `root`: (reply, tool calls, usage). A rate limit waits 30 s, or moves to the model's fallback at once; any
    other failure moves to the fallback when there is one. A turn that still fails is a reply that says so, with no change.
    PaymentRequired is never caught: the verify halts on it."""
    back = fc_models.fallback_for(model)
    try:
        return fc_implement.implementer(root, model, prompt)[1:]
    except fc_models.PaymentRequired:
        raise
    except fc_models.RateLimited as e:
        say(f"fix    {e.why}; " + (f"retrying on {back}" if back else "waiting 30s and retrying once"))
        if not back:
            time.sleep(30)
    except Exception as e:  # noqa: BLE001
        if not back:
            return f"fix call failed: {e}", 0, {"cost": 0.0}
        say(f"fix    {model} errored; retrying on {back}")
    try:
        return fc_implement.implementer(root, back or model, prompt)[1:]
    except fc_models.PaymentRequired:
        raise
    except Exception as e2:  # noqa: BLE001
        return f"fix call failed: {e2}", 0, {"cost": 0.0}
