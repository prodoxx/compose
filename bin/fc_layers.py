import json, os, re, shlex, sys, time
from pathlib import Path
import fc_config, fc_core, fc_herdr, fc_layerapply, fc_layercache, fc_layergroup, fc_message, fc_proof, fc_tasks, fc_stackhold, fc_worktree


group_units, group_by_record = fc_layergroup.group_units, fc_layergroup.group_by_record  # moved to keep this module short; tests and callers still find them here

def layer_prefix(repo, proj):
    """Review layer branches are `<prefix>layer-NN`, named from the task prefix: the prefix recorded in verify.json (written when
    layers are first built) wins, else `fc_worktree.task_prefix(repo, proj)`, so a project whose `fast/<project>/` task branches
    exist, locally or as remote-tracking refs, keeps `fast/<project>/layer-NN`, and a new project names its layers from its
    stored branch."""
    cfg = fc_core.project_config(proj)
    if cfg.get("layer_prefix"):
        return cfg["layer_prefix"]
    return fc_worktree.task_prefix(repo, proj)

def layer_branches(repo, proj):
    """The project's layer branches, bottom first. Only `<prefix>layer-<digits>` is a layer: a backup such as `layer-01-prerebase` is not."""
    prefix = layer_prefix(repo, proj)
    return sorted((r for r in fc_worktree.heads(repo) if re.fullmatch(rf"{re.escape(prefix)}layer-\d+", r)), key=lambda r: int(r.rsplit("layer-", 1)[1]))

def branch_tips(repo, prefix):
    """{branch: its tip} for every local branch that starts with `prefix`, in one call."""
    out = fc_core.sh(["git", "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", f"refs/heads/{prefix}*"], repo).stdout.splitlines()
    return dict(l.rsplit(" ", 1) for l in out if " " in l)

def chain_order(repo, proj):
    """Branches bottom to top, in stack_order (deps, then id), except that ancestry wins: a branch whose tip already contains
    another's sits above it (a rebase can never move a commit below history it contains). Only real ancestry counts: a task
    based on a low layer has as many commits as the layer above its base, and is not on that layer's line."""
    order, prefix = fc_worktree.stack_order(repo, proj), fc_worktree.task_prefix(repo, proj)
    tip = branch_tips(repo, prefix)
    below = {b: set() for b in order}  # b -> the other branches its tip contains; one at the same tip is no constraint
    for a in order:
        held = fc_core.sh(["git", "for-each-ref", "--contains", tip[a], "--format=%(refname)", f"refs/heads/{prefix}*"], repo).stdout.split()
        for b in (r.removeprefix("refs/heads/") for r in held):
            if b in below and tip[b] != tip[a]:
                below[b].add(a)
    out = []
    while order:  # ancestry has no cycles, so some branch always has everything it contains placed
        b = next(b for b in order if below[b] <= set(out))
        out.append(b)
        order.remove(b)
    return out

def stack_top(repo, proj):
    """The commit of the stack top, which a verify stands on, read without its rebase or its checkout."""
    chain = chain_order(repo, proj)
    return fc_proof.commit_of(repo, proj, chain[-1] if chain else None)

def before_roll_up(repo, proj, top=None):
    """Judge the criteria again at the stack top (or at `top`) before a story rolls up: the roll-up trusts results/proof.json as it is. Like the Linear update it goes before, it never stops a run, and without a Linear key there is none."""
    if not fc_config.LINEAR_KEY:
        return
    try:
        fc_proof.refresh(repo, proj, top or stack_top(repo, proj))
    except Exception as e:  # noqa: BLE001
        fc_core.say(f"proof  not judged again ({str(e)[:200]}); the roll-up reads the last answer")

def tip_copy(repo, proj, trunk):
    """(the commit the chain holds as a rebased copy of `trunk`'s tip, whether it is the newer of the two), or ("", False) when it holds none.
    The stack was rebased onto a new base by hand (`git rebase --update-refs` leaves a branch checked out in the project worktree where it
    was), so one of the two sits on the old base. A rebase keeps a commit's author, date and subject, which tell its copy; no layer holds
    one of a trunk the layers stand on, whose tip every layer contains already. The newer is the one with more commits over what the two
    share: the copy carries the base's new commits, and a trunk set onto rebased layers carries them where the old chain's copy does not (#540)."""
    layers = chain_order(repo, proj)
    if not layers:
        return "", False
    fmt = "--format=%H%x09%at%x09%ae%x09%s"
    tip = fc_core.sh(["git", "log", "-1", fmt, trunk], repo).stdout.strip().partition("\t")[2]
    held = fc_core.sh(["git", "log", fmt, *layers, "--not", trunk], repo).stdout.splitlines()
    copy = next((l.partition("\t")[0] for l in held if tip and l.partition("\t")[2] == tip), "")
    if not copy:
        return "", False
    shared = fc_core.sh(["git", "merge-base", trunk, copy], repo, check=False).stdout.strip()
    over = lambda c: int(fc_core.sh(["git", "rev-list", "--count", f"{shared}..{c}"], repo, check=False).stdout.strip() or 0) if shared else 0
    return copy, over(copy) > over(trunk)

def trunk_copy(repo, proj, trunk):
    """The newer rebased copy of `trunk`'s tip that the chain holds (tip_copy), or "" when it holds none or the trunk is the newer: the trunk moves forward onto it, never back (#500, #540)."""
    copy, newer = tip_copy(repo, proj, trunk)
    return copy if newer else ""

def held_stop(repo, wt, branch):
    """Why `branch` cannot be checked out in the stack worktree `wt`, as the start of a STOP line, or "" when it can: another
    worktree has it checked out (a scratch one an agent left, say). That worktree is named, never moved."""
    path = fc_worktree.branch_holder(repo, branch, wt)
    q = shlex.quote(path)
    return f"branch {branch} is checked out at {path}; free it (git -C {q} checkout --detach, or git worktree remove {q})" if path else ""

STACK_STOP = ""  # why the last linearize stopped short, with the commands that resolve it; empty when the chain is whole

def chain_conflict(b, prev, files, upstream, source, commit="", drop=()):
    """The STACK_STOP of a chain rebase of `b` onto `prev` that conflicted in `files` (at `commit`, "<sha> <subject>", when git
    says which), with the command that resolves it. `drop`: the commits of b that prev holds already under other hashes; the
    rebase left them out, so the command does too (an interactive rebase with them removed)."""
    git = f"git rebase {'-i ' if drop else ''}--onto {prev} {upstream}"
    left = f" (drop {', '.join(d[:7] for d in drop)}, which {prev} holds already)" if drop else ""
    return (f"{b} conflicts when rebased onto {prev} in {files}" + (f" (at {commit})" if commit else "") + "; the layers below it are kept. Resolve by hand: "
            f"git checkout {b} && {git} ({source}){left}, then re-run")

DROP_PICKS = ("import os, sys; drop = os.environ['COMPOSE_DROP'].split(); todo = open(sys.argv[1]).read().splitlines(True); "
              "keep = [l for l in todo if not (l.startswith('pick ') and any(d.startswith(l.split()[1]) for d in drop))]; open(sys.argv[1], 'w').writelines(keep)")

def already_in_base(repo, base, b, upstream):
    """The commits of `upstream..b` whose change `base` holds already under another hash (the same patch-id: git cherry), oldest first.
    `git rebase --onto base upstream` compares them with `upstream` only, so copies of a lower layer's commits that sit in `base`
    and not in `upstream` would be replayed, and conflict where the layer below changed the same file later."""
    out = fc_core.sh(["git", "cherry", base, b, upstream], repo, check=False).stdout
    return [l.split()[1] for l in out.splitlines() if l.startswith("- ")]

def rebase_layer(wt, prev, upstream, b, drop=()):
    """Rebase the checked out `b` onto `prev`, replaying `upstream..b` without the commits in `drop`. The completed process."""
    if not drop:
        return fc_core.sh(["git", "rebase", "-q", "--onto", prev, upstream], wt, check=False)
    if all(c in drop for c in fc_core.sh(["git", "rev-list", "--no-merges", f"{upstream}..{b}"], wt).stdout.split()):
        return fc_core.sh(["git", "reset", "-q", "--hard", prev], wt, check=False)  # b adds nothing of its own: it is prev
    env = {**os.environ, "COMPOSE_DROP": " ".join(drop), "GIT_SEQUENCE_EDITOR": f"{shlex.quote(sys.executable)} -c {shlex.quote(DROP_PICKS)}"}
    return fc_core.sh(["git", "rebase", "-q", "-i", "--no-autosquash", "--empty=drop", "--onto", prev, upstream], wt, check=False, env=env)

def restore_branch(repo, proj, branch, tip):
    """Put back a branch fc_worktree.replace_branch set aside when its rebuild never started: at its old tip, with the set-aside ref
    gone. False when the branch exists again or there was no tip."""
    if not tip or fc_core.sh(["git", "rev-parse", "--verify", "-q", branch], repo, check=False).stdout.strip():
        return False
    fc_core.sh(["git", "branch", branch, tip], repo)
    fc_core.sh(["git", "update-ref", "-d", f"refs/compose/replaced/{proj.name}/{branch.removeprefix(fc_worktree.task_prefix(repo, proj))}/{tip}"], repo, check=False)
    return True

def replaced_tip(repo, proj, branch):
    """The newest old tip set aside for `branch` ("" when none): a stack run replaces its layers before run_task starts, so run_task finds the tip here."""
    tips = [t for b, t in fc_worktree.replaced_tips(repo, proj) if b == branch]
    return fc_core.sh(["git", "rev-list", "--no-walk", *tips], repo).stdout.split()[0] if len(tips) > 1 else "".join(tips)

def old_tips(repo, branch):
    """Every tip the branch's reflog holds."""
    return dict.fromkeys(fc_core.sh(["git", "log", "-g", "--format=%H", branch, "--"], repo, check=False).stdout.split())

class Reflogs(dict):
    """{branch: every tip it had}, read from git when first asked, for all of `branches` in one call: a chain nothing is rebased in never reads them (#584)."""
    def __init__(self, repo, seed, branches):
        super().__init__(seed)
        self.repo, self.branches = repo, branches

    def __missing__(self, b):
        todo = [x for x in dict.fromkeys([b, *self.branches]) if x not in self]
        out = fc_core.sh(["git", "log", "-g", "--format=%gd %H", *todo, "--"], self.repo, check=False)
        got = {x: {} for x in todo}
        for sel, _, c in (l.partition(" ") for l in out.stdout.splitlines()):
            got.get(sel.rpartition("@{")[0], {})[c] = None
        self.update(got if out.returncode == 0 else {b: old_tips(self.repo, b)})
        return self[b]

class Above(dict):
    """{commit: its parents} for the commits `b` holds that `trunk` does not, read with one git call; `depth`: how many of them each one stands on, itself included."""
    def __init__(self, repo, trunk, b):
        super().__init__((c, ps) for c, *ps in (l.split() for l in fc_core.sh(["git", "rev-list", "--topo-order", "--parents", b, f"^{trunk}"], repo).stdout.splitlines()))
        self.depth = {}
        for c in reversed(self):
            under = [p for p in self[c] if p in self]
            self.depth[c] = len(self.below(c)) if len(under) > 1 else self.depth[under[0]] + 1 if under else 1

    def below(self, c):
        """`c` and the commits under it that the trunk does not hold; none for a commit of the trunk."""
        out, todo = set(), [c]
        while todo:
            x = todo.pop()
            if x in self and x not in out:
                out.add(x)
                todo += self[x]
        return out

def linearize(repo, proj, trunk, wt, through=(), rebuild=()):
    with fc_stackhold.stack_hold(proj, "rebasing the layers"):
        return _linearize(repo, proj, trunk, wt, through, rebuild)

def _linearize(repo, proj, trunk, wt, through=(), rebuild=()):
    """Rebase the project's unmerged task branches into one chain on the current trunk tip, layer on layer, inside the CLI's
    worktree. Returns the branches that now form a clean chain; a conflict stops the chain there and is reported, and STACK_STOP
    says where: a caller that acts on the stack top (verify, top, the stack) refuses the partial chain then. With `through`, the
    chain holds only those branches and stops once the last of them is placed: the others, held back, stay as they are, carrying what they were built on.
    `rebuild`: the branches the caller is about to build again (their old tips are in `replaced`). A layer that stands on one of them
    and does not rebase without it needs its code: it is left as it is, not a stop, and goes onto the new layer once that exists."""
    global STACK_STOP
    STACK_STOP = ""
    chain = chain_order(repo, proj)
    linear, prev = [], trunk
    replaced = fc_worktree.replaced_tips(repo, proj)
    prefix = fc_worktree.task_prefix(repo, proj)
    tips = list(replaced)  # (branch, a tip it no longer has): rebuilt layers, plus every layer this pass rebases
    before, now, had = {}, {}, Reflogs(repo, {trunk: old_tips(repo, trunk)}, chain)  # branch -> its tip before this pass rebased it, its tip in the chain, every tip it had
    contains = lambda anc, b: fc_core.sh(["git", "merge-base", "--is-ancestor", anc, b], repo, check=False).returncode == 0
    waiting, grounded, heads = set(through), {}, branch_tips(repo, prefix)  # grounded: whether a layer's own tip is a commit of the trunk, asked when needed; heads: every tip as the pass starts
    tip = lambda b: heads.get(b) or fc_core.sh(["git", "rev-parse", b], repo).stdout.strip()
    for b in chain:
        if through and b not in through:  # held back: not in the chain, so the ones above it carry none of its commits
            continue
        above = contains(prev, b)
        # What b adds over the trunk, read once: asking git about each layer below it, for each layer, took most of an hour on a long chain (#584).
        own = Above(repo, trunk, b) if replaced or not above else {}
        # A replaced layer's old commits are dropped even while it is not back in the chain (still running, failed, or moved
        # above b by a re-plan): b may already sit on prev and carry them.
        # b's own tip is no old base of it: a replaced layer that stood at b's tip (it added nothing of its own) must not drop b's commit (#605).
        head = next(iter(own), "")
        stale = [t for rb, t in replaced if rb != b and t in own and t != head and not contains(t, prev)]
        if stale or not above:
            # b still carries the old commits of what it was built on: a layer below that was rebuilt or rebased, a layer still
            # chained as it was but now below a new one, or the trunk itself when it was rewritten (rebased onto a moved main).
            # Replay only b's own commits: start above the deepest tip it was built on whose work the chain already holds, or
            # that is being rebuilt: one recorded in this pass (a replaced layer, or a layer rebased just now), a chained layer
            # as it is now, or one in the reflog of a layer below (b may sit on the old tip of any of them), which holds a rewrite made
            # before this pass, by hand or by a redo whose replaced ref is gone, or one in the trunk's reflog, the base of a layer cut on the trunk.
            # A reflog tip that the layer's own tip sits below is no rewrite: the layer was moved back (its commits moved up
            # by hand to b), so those commits are b's own now.
            old = [(t, "the old base recorded in this pass") for rb, t in tips if t in own and (rb in linear or t in stale)]
            old += [(now[x], f"{x}, the chained layer it sits on") for x in linear if now[x] in own]
            for x in reversed(linear):
                start = before.get(x) or now[x]
                if x not in grounded:
                    grounded[x] = contains(start, trunk)
                old += [(t, f"the old base from the reflog of {x}") for t in had[x] if t in own and (t == start or not (grounded[x] or start in own and start in own.below(t)))]
            old += [(t, f"the old base from the reflog of {trunk}") for t in had[trunk] if t in own]
            # The commit that b and prev share is a base the chain holds whatever was rewritten: a layer cut from the same
            # parent as prev (one that `through` left out of `linear`, so it is no candidate above) replays only its own commits.
            shared = fc_core.sh(["git", "merge-base", prev, b], repo, check=False).stdout.strip()
            old += [(shared, f"the commit it shares with {prev}")] if shared else []
            upstream, source = max(old, key=lambda o: own.depth.get(o[0], 0)) if old else (prev, "no old base found: a plain rebase")
            before[b] = tip(b)
            tips.append((b, before[b]))
            drop = already_in_base(repo, prev, b, upstream)
            if held := held_stop(repo, wt, b):  # git would refuse the checkout below with a traceback
                STACK_STOP = f"{b} needs a rebase onto {prev}, and {held}; then re-run"
                fc_core.say(f"stack  STOP  {STACK_STOP}")
                break
            fc_core.sh(["git", "checkout", "-q", b], wt)
            r = rebase_layer(wt, prev, upstream, b, drop)
            heads.pop(b, None)  # it moved
            if r.returncode:
                files = ", ".join(fc_core.sh(["git", "diff", "--name-only", "--diff-filter=U"], wt, check=False).stdout.split()) or no_file_named(r)
                at = fc_core.sh(["git", "log", "-1", "--format=%h %s", "REBASE_HEAD"], wt, check=False).stdout.strip()
                fc_core.sh(["git", "rebase", "--abort"], wt, check=False)
                fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
                carried = [rb for rb, t in replaced if rb in rebuild and rb != b and contains(t, b)]
                if carried:  # it stands on a layer this run builds again: its own commits need that code, so they wait for the new layer
                    fc_core.say(f"stack  wait  {b} stands on {', '.join(carried)}, which this run builds again; it is rebased onto the new layer then")
                    continue
                STACK_STOP = chain_conflict(b, prev, files, upstream, source, at, drop)
                fc_core.say(f"stack  STOP  {STACK_STOP}")
                break
        linear.append(b)
        prev = b
        now[b] = tip(b)
        waiting.discard(b)
        if through and not waiting:
            break
    fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
    for rb, t in replaced:  # an old tip no layer carries any more is done with
        if not set(chain) & set(fc_core.sh(["git", "for-each-ref", "--contains", t, "--format=%(refname:lstrip=2)", f"refs/heads/{prefix}*"], repo, check=False).stdout.split()):
            fc_core.sh(["git", "update-ref", "-d", f"refs/compose/replaced/{proj.name}/{rb.removeprefix(prefix)}/{t}"], repo, check=False)
    return linear

REVIEW_LAYER_LINES = 300  # verify.json `review_layer_lines` changes it
_facts = {}  # full commit hash -> its commit_facts: a commit never changes, and a stack asks several times about each (#584)

def commit_facts(repo, c):
    """(files, changed lines, {generated file: lines}) of one commit. Lockfiles are not counted: nobody reads them. A file the
    commit deletes whole counts one line, as `branch_budget` sizes a task branch: the change is the deletion, not its content."""
    if c in _facts:
        return _facts[c]
    if known := fc_layercache.info(c):
        deleted, stat = known["deleted"], known["numstat"]
    else:
        deleted = set(fc_core.sh(["git", "show", "--diff-filter=D", "--name-only", "--no-renames", "--format=", c], repo).stdout.splitlines())
        stat = [l.split("\t", 2) for l in fc_core.sh(["git", "show", "--numstat", "--no-renames", "--format=", c], repo).stdout.splitlines()]
    files, counted, generated = [], 0, {}
    for a, d, f in stat:
        n = (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)  # a binary file shows "-"
        files.append(f)
        if fc_worktree.GENERATED_RE.search(f):
            generated[f] = generated.get(f, 0) + n
        else:
            counted += 1 if f in deleted else n
    if len(c) == 40:
        _facts[c] = files, counted, generated
    return files, counted, generated

def learnings_only(repo, c):
    """Whether commit c touches files and every one is a trail learning, as the commit a planning session leaves on the project branch."""
    files = commit_facts(repo, c)[0]
    return bool(files) and all(f.startswith(".trail/learnings/") for f in files)

def recorded_learnings(repo, proj, base, landed=()):
    """The commit_keys of the learnings_only commits that a recorded, unlanded layer other than the learnings layer holds: recorded
    there before learnings had a layer of their own, they stay in it, so its open PR keeps what it shows."""
    rec_file = Path(proj) / "layers.json"
    keys, below = set(), base
    for b, held in (json.loads(rec_file.read_text()) if rec_file.exists() else {}).items():
        own = fc_core.sh(["git", "rev-list", "--no-merges", f"{below}..{b}"], repo, check=False)
        if b in landed or own.returncode:
            continue
        below = b
        if "learnings" not in held:
            keys |= {fc_layerapply.commit_key(repo, c) for c in own.stdout.split() if learnings_only(repo, c)}
    return keys

def test_writers(proj, tasks):
    """(task id, first report, last report) of each run of a task's test-writing teammate `tests-NNN`, in epoch seconds, the latest
    started first: it made its commits between its first and last report, and a run ends with its `done`. A writer redone later has
    one span per run, never one over the gap between them, which holds other writers' commits. Writers of one test file never run
    at once, and a later one starts only once the earlier one's commits are collected, so the latest whose span holds a commit's
    author date made it."""
    spans = []
    for t in tasks:
        f = Path(proj) / "results" / "crew" / f"{fc_herdr.agent_name(proj.name, f'tests-{t}')}.status"
        run = []
        for l in f.read_text().splitlines() if f.exists() else []:
            if not l.strip():
                continue
            r = json.loads(l)
            run.append(time.mktime(time.strptime(r["at"], "%Y-%m-%d %H:%M:%S")))
            if r.get("state") == "done":
                spans.append((t, min(run), max(run)))
                run = []
        if run:
            spans.append((t, min(run), max(run)))
    return sorted(spans, key=lambda s: -s[1])

def review_units(repo, proj, base, trunk, chain, held=(), kept=()):
    """The project's work as ordered units: every commit the project branch carries over `base` that no task owns (groundwork,
    one unit per commit), then each chain task with its acceptance-test commits first and its own commits after. A test commit
    is a task's when every file it touches is in that task's `protected:`; when its author date falls in the span of a test
    writer whose task protects its files, it is that writer's task's alone. The tests of a task not in the chain yet ride with
    the first one whose own commits edit their files (it was built on them), else the last one; a test that edits lines an earlier
    commit placed (it does not apply without it) rides with that commit instead, so it never lands in a layer above the code that
    satisfies it. The layers must apply: an owned commit goes to its writer's task, or without one to the first task that
    protects its files, as long as it applies there without the earlier commits on its files placed higher (a test written in
    its own part of a shared file skips them; one written on top of them does not). Else it goes no lower than the highest of
    them, to the first task at or above it that protects its files; one no task owns is a groundwork unit of its own right
    above the highest one's unit, never inside it. A commit no chain task owns is left out when it was written for a `held` task
    (or has no known writer and only held tasks protect its files); one written for any other task is placed as above. A unit's `owned` says which tasks each of its test commits is for (its writer's
    task, else every task that protects its files), so build_layers can tell where a task's tests exist. Every learnings_only commit,
    on the project branch or a task branch, is in one `learnings` unit, first, and in no other, except one whose commit_key is
    in `kept` (recorded_learnings), which is placed as any other commit."""
    learning = lambda c: learnings_only(repo, c) and not (kept and fc_layerapply.commit_key(repo, c) in kept)
    protected = {m["id"]: set(m["protected"]) for m in fc_tasks.code_tasks(fc_tasks.load_tasks(proj))}
    ids = [b.removeprefix(fc_worktree.task_prefix(repo, proj)) for b in chain]
    def unit(name, commits, key=None):
        facts = [commit_facts(repo, c) for c in commits]
        gen = {}
        for _, _, g in facts:
            for f, n in g.items():
                gen[f] = gen.get(f, 0) + n
        return {"name": name, "key": key or name, "commits": commits, "lines": sum(n for _, n, _ in facts), "generated": gen,
                "owned": {c: of[c] for c in commits if c in of}}
    # slot 2i is task i's unit, 2i+1 the groundwork right above it; placed: (commit, slot, files) of each commit placed in one
    segs = fc_layercache.segments(repo, trunk, chain, branch_tips(repo, fc_worktree.task_prefix(repo, proj)))  # each chain task's own commits, read in one call
    edits = [set(" ".join(f for c in s for f in fc_layercache.info(c)["files"]).split()) for s in segs] if segs else \
            [set(fc_core.sh(["git", "log", "--no-merges", "--name-only", "--no-renames", "--format=", f"{a}..{b}"], repo).stdout.split())
             for a, b in zip([trunk, *chain], chain)]  # the files each chain task's own commits touch
    ground, slots, placed, writers, of, learned = [], {}, [], test_writers(proj, protected), {}, []
    for c, at in (l.split() for l in fc_core.sh(["git", "log", "--reverse", "--no-merges", "--format=%H %at", f"{base}..{trunk}"], repo).stdout.splitlines()):
        if learning(c):
            learned.append(c)
            continue
        files = set(commit_facts(repo, c)[0])
        writer = next((t for t, a, b in writers if a <= int(at) <= b and files and files <= protected[t]), None)
        owners = [i for i, t in enumerate(ids) if files and files <= protected.get(t, set()) and writer in (None, t)]
        protectors = {t for t in protected if files and files <= protected[t]}
        if not owners and files and (writer in held if writer else protectors and protectors <= set(held)):
            continue  # written for a held task, or with no writer known and only held tasks protect its files
        on = [(p, s) for p, s, f in placed if f & files]
        floor = max((s for _, s in on), default=None)
        if not owners and files and any(files <= protected[t] for t in set(protected) - set(ids)):
            owners = [floor // 2 if on and fc_layerapply.supersedes(repo, c, [p for p, _ in on]) else next((i for i, e in enumerate(edits) if e & files), len(ids) - 1)]
        fits = lambda slot: floor is None or slot >= floor or fc_layerapply.applies_without(repo, c, [p for p, s in on if s > slot], files)
        if owners:
            slot = next((2 * i for i in owners if fits(2 * i)), floor)
            of[c] = [ids[i] for i in owners]
        else:
            slot = None if floor is None else floor | 1
        if slot is None:
            ground.append(unit("groundwork", [c]))
        else:
            slots.setdefault(slot, []).append(c)
            placed.append((c, slot, files))
    units, prev = ground, trunk
    for i, (b, t) in enumerate(zip(chain, ids)):
        own = segs[i] if segs else fc_core.sh(["git", "rev-list", "--reverse", "--no-merges", f"{prev}..{b}"], repo).stdout.split()
        learned += [c for c in own if learning(c)]  # a learning edited after the tasks were built sits above them
        units.append(unit(t, slots.get(2 * i, []) + [c for c in own if c not in learned]))
        units += [unit("groundwork", [c], f"groundwork after {t}") for c in slots.get(2 * i + 1, [])]
        prev = b
    units = toolchain_first(repo, units, {m["id"] for m in fc_tasks.code_tasks(fc_tasks.load_tasks(proj)) if m.get("kind") == "toolchain"})
    return ([unit("learnings", learned)] if learned else []) + units  # learnings touch no code, so their layer applies on the bare base

def toolchain_first(repo, units, toolchain):
    """`units` with each `toolchain` task's unit moved to the bottom, below groundwork, so every layer has the tools verify's checks
    run (a Storybook build, a new lint). It moves only past units that touch none of its files, so the layers still replay the
    chain; one that cannot stays where it is and says which files hold it."""
    seen = {}
    def files(u):
        for c in u["commits"]:
            if c not in seen:
                seen[c] = set(commit_facts(repo, c)[0])
        return set().union(*(seen[c] for c in u["commits"]))
    low, rest = [], []
    for u in units:
        if u["name"] in toolchain:
            hit = [x for x in rest if files(x) & files(u)]
            if not hit:
                low.append(u)
                continue
            shared = sorted(set().union(*(files(x) for x in hit)) & files(u))
            fc_core.say(f"stack  note  toolchain task {u['name']} stays above {', '.join(dict.fromkeys(x['name'] for x in hit))}: "
                        f"it changes {', '.join(shared)} too, so a check its tools bring fails below its layer")
        rest.append(u)
    return low + rest

def layer_message(repo, proj, c, conv=None):
    """(message, why) for the message commit c has in a layer when it differs from its own: the one `compose reword` chose for it,
    else its own with the process scrubbed out when it breaks the commit rules (scrub_message), `why` naming that rule.
    None when its own stands."""
    known = fc_layercache.info(c)
    own = known["message"] if known else fc_core.sh(["git", "show", "-s", "--format=%B", c], repo).stdout.strip()
    chosen = fc_layerapply.rewords(proj).get(fc_layerapply.commit_key(repo, c))
    if chosen:
        return (chosen["message"], "chosen with compose reword") if chosen["message"] != own else None
    if not (why := fc_message.message_problem(own, conv)):
        return None
    files = " ".join(known["files"]).split() if known else fc_core.sh(["git", "show", "--name-only", "--no-renames", "--format=", c], repo).stdout.split()
    return fc_message.scrub_message(own, files, conv), why

ALREADY = "already in the layer"

def cherry_pick_same(wt, c, message=None):
    """Cherry-pick keeping the original committer and date, so a layer rebuilt from unchanged commits gets the same hashes and
    a resubmit pushes nothing new; `message` replaces the commit's own. None when it applied, else the files it conflicts in
    (aborted, so the tree is as before). ALREADY when the commit has a change but the layer holds that change already: git stops
    on a pick that becomes empty with nothing in conflict, and the tree is as before."""
    who = fc_layercache.info(c)["committer"] if fc_layercache.info(c) else fc_core.sh(["git", "show", "-s", "--format=%cn%n%ce%n%cI", c], wt).stdout.splitlines()
    env = {**os.environ, "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1], "GIT_COMMITTER_DATE": who[2]}
    p = fc_core.sh(["git", "cherry-pick", "--allow-empty", c], wt, check=False, env=env)
    if p.returncode == 0:
        if message:
            fc_core.sh(["git", "commit", "--amend", "--allow-empty", "-q", "-m", message], wt, env=env)
        return None
    conflicts = fc_core.sh(["git", "diff", "--name-only", "--diff-filter=U"], wt, check=False).stdout.split()
    empty = not conflicts and fc_core.sh(["git", "diff", "--quiet", "HEAD"], wt, check=False).returncode == 0
    fc_core.sh(["git", "cherry-pick", "--abort"], wt, check=False)
    if empty or conflicts:
        return ALREADY if empty else conflicts
    return [no_file_named(p, [l[3:] for l in fc_core.sh(["git", "status", "--porcelain"], wt, check=False).stdout.splitlines()])]

def no_file_named(p, dirty=()):
    """What a failed git command `p` leaves to say when no file is in conflict: that, git's own last words, and the files the worktree holds
    uncommitted (`dirty`), which a pick refuses to go over: a file a check or a person left in the stack worktree (#624)."""
    words = " ".join((p.stderr or p.stdout or "").split())[-200:]
    return ("no file git names" + (f" (git said: {words})" if words else "")
            + (f"; the worktree holds uncommitted {', '.join(dirty[:5])}{' and more' * (len(dirty) > 5)}, which a pick will not go over: commit or remove them, then re-run" if dirty else ""))

def record_layers(proj, layers):
    """Remember which tasks each layer holds once the stack is submitted: from then on a layer has a PR, so its tasks stay in it.
    A land in progress (land.json) belongs to the layers it started from, so it ends here."""
    (Path(proj) / "results" / "land.json").unlink(missing_ok=True)
    fc_core.atomic_write(Path(proj) / "layers.json", json.dumps({l["branch"]: list(dict.fromkeys(l.get("keys", l["tasks"]))) for l in layers}, indent=2))

def already_on(repo, base, unit):
    """Whether every commit of `unit` would cherry-pick onto `base` as nothing: its change is in `base` already, as when the layer that
    held it was squash merged. A merge that conflicts is not already there."""
    tree = fc_core.sh(["git", "rev-parse", f"{base}^{{tree}}"], repo).stdout.strip()
    def empty(c):
        m = fc_core.sh(["git", "merge-tree", "--write-tree", f"--merge-base={c}^", base, c], repo, check=False)
        return m.returncode == 0 and m.stdout.split()[0] == tree
    return all(empty(c) for c in unit["commits"])

def differing_files(changed, tasks, held):
    """The files of `changed` (layers' top against the chain's) that make the layers differ from the chain: all but the protected files of the `held` tasks, which the layers leave out on purpose."""
    skip = {f for m in tasks if m["id"] in held for f in m["protected"]}
    return [f for f in changed if f not in skip]

def build_layers(repo, proj, base, trunk, chain, wt, budget, max_prs=None, held=(), landed=()):
    """Cut the project into review layers on `base`: branches `<layer_prefix>layer-NN`, each at most `budget` counted lines
    (groundwork first, then tasks with their tests), rebuilt from the commits every time. Returns [{branch, base, tasks, lines,
    generated, commits, units, tested}] (base: what the layer was cut on, `base` for the lowest and the tip below for the rest; units: the commits of each entry of tasks, in order; tested: the tasks whose `test` the gate
    runs on the layer: the lowest one that holds a task's code and every test commit written for it). The layers are built on a detached HEAD and
    the layer branches move only once all of them are built and add up to the same tree as the task chain; else nothing is
    changed, STACK_STOP says why, and it returns None."""
    fc_layercache.prime(repo, f"^{base}", trunk, chain[-1], *layer_branches(repo, proj))  # every commit's facts in one call, not three for each
    units = review_units(repo, proj, base, trunk, chain, held, recorded_learnings(repo, proj, base, landed))  # groundwork is layers of its own, never mixed into a task's
    groups = group_by_record(proj, units, budget, max_prs, landed, lambda u: already_on(repo, base, u))
    layers, tips, prev, prefix = [], [], base, layer_prefix(repo, proj)
    code_at, test_at = {}, {}  # task -> index of the layer with its code, and of the last layer with a test commit for it
    cfg_file = Path(proj) / "verify.json"
    if cfg_file.exists() and fc_core.project_config(proj).get("layer_prefix") != prefix:  # recorded once, so later stacks never have to guess
        fc_core.atomic_write(cfg_file, json.dumps({**fc_core.project_config(proj), "layer_prefix": prefix}, indent=2))
    kept = "the layers and the stack are left as they were"
    conv = fc_core.commit_convention(proj)
    first_line = lambda c: fc_core.sh(["git", "show", "-s", "--format=%s", c], repo).stdout.strip()
    def stop(why):
        global STACK_STOP
        fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
        STACK_STOP = why
        fc_core.say(f"stack  STOP  {why}")
    recorded = {b for b, _, _ in groups}
    note = lambda said, line: (said.append(line), fc_core.say(line))
    def pick(g, i, said):
        """Cherry-pick group `g`'s commits onto the layer below: ([each unit's commits as built], the tip, whether it adds nothing), None when one did not apply."""
        fc_core.sh(["git", "checkout", "-q", "--detach", prev], wt)
        units = []
        for u in g:
            units.append([])
            for c in u["commits"]:
                message, why = layer_message(repo, proj, c, conv) or (None, "")
                if message:
                    note(said, f"stack  note  {c[:7]} message: {first_line(c)!r} becomes {message.splitlines()[0]!r}: {why}")
                conflicts = cherry_pick_same(wt, c, message)
                if conflicts == ALREADY:  # its change is in the layer below or in this layer already: nothing to place
                    note(said, f"stack  note  {c[:7]} {first_line(c)!r} is on layer {i}'s base already; left out of the layer")
                    continue
                if conflicts is not None:
                    files = ", ".join(conflicts) or "no file git names"
                    if fc_core.sh(["git", "merge-base", "--is-ancestor", base, trunk], repo, check=False).returncode:  # trunk is behind base
                        at = fc_core.sh(["git", "rev-parse", "--short", base], repo).stdout.strip()
                        stop(f"{c[:7]} does not apply on layer {i}: {trunk} conflicts with {base} {at} in {files}; {kept}. "
                             f"Rebase {trunk} onto {base}, then re-run")
                    else:
                        stop(f"{c[:7]} does not apply on layer {i} (conflicts in {files}); {kept}")
                    return None
                units[-1].append(fc_core.sh(["git", "rev-parse", "HEAD"], wt).stdout.strip())
        now = fc_core.sh(["git", "rev-parse", "HEAD", prev], wt).stdout.split()
        return units, now[0], len(set(now)) == 1
    cache, fresh = fc_layercache.load(proj), {}
    rules = fc_layercache.digest()
    below = fc_core.sh(["git", "rev-parse", base], repo).stdout.strip()  # what the next layer stands on, as its key names it
    for i, (rec_branch, g, folded) in enumerate(groups, 1):  # a new layer is numbered above the landed ones, and never takes a recorded name
        branch = rec_branch or next(f"{prefix}layer-{n:02d}" for n in range(i + len(landed), 1000) if f"{prefix}layer-{n:02d}" not in recorded)
        recorded.add(branch)  # the next new layer must not take this name too (#624: two layer-03s, the second cut over the first)
        key, said = fc_layercache.layer_key(below, [u["commits"] for u in g], proj, conv, rules), []
        if (hit := cache.get(key)) and fc_layercache.alive(repo, hit):  # the same inputs on the same tip are the same commits: nothing to pick again (#584)
            units, head, nothing = hit["units"], hit["tip"], hit["tip"] == below
            said = hit["said"]
            [fc_core.say(line) for line in said]
        elif (built := pick(g, i, said)) is None:
            return None
        else:
            units, head, nothing = built
        fresh[key], below = {"tip": head, "units": units, "said": said}, head
        if nothing:  # nothing over the layer below: the base holds it, or its tasks changed nothing
            fc_core.say(f"stack  note  {', '.join(dict.fromkeys(u['name'] for u in g))} adds nothing over the layers below, so it gets no layer")
            continue
        gen = {}
        for u in g:
            for f, n in u["generated"].items():
                gen[f] = gen.get(f, 0) + n
        layers.append({"branch": branch, "base": prev, "tasks": [u["name"] for u in g], "keys": [u["key"] for u in g], "lines": sum(u["lines"] for u in g), "generated": gen,
                       "commits": [c for cs in units for c in cs], "units": units,
                       **({"fold_cap": max_prs} if folded else {})})
        for u in g:
            if u["name"] not in ("groundwork", "learnings"):
                code_at[u["name"]] = len(layers) - 1
            for ts in u.get("owned", {}).values():
                test_at.update({t: len(layers) - 1 for t in ts})
        prev = head
        tips.append(prev)
    fc_core.sh(["git", "checkout", "-q", "--detach", trunk], wt, check=False)
    if layers and fc_core.sh(["git", "merge-base", "--is-ancestor", base, chain[-1]], repo, check=False).returncode == 0:
        differ = differing_files(fc_core.sh(["git", "diff", "--name-only", prev, chain[-1]], repo).stdout.split(), fc_tasks.code_tasks(fc_tasks.load_tasks(proj)), held)
        if differ:
            stop(f"the layers differ from {chain[-1]} in {', '.join(differ)}; {kept}")
            return None
    for l in layers:
        l["tested"] = []
    for t, at in code_at.items():  # a task is tested on the lowest layer with its code and its tests, which may be above its code
        layers[max(at, test_at.get(t, 0))]["tested"].append(t)
    for l, tip in zip(layers, tips):
        fc_core.sh(["git", "branch", "-f", l["branch"], tip], repo)
    for old in layer_branches(repo, proj):
        if old not in {l["branch"] for l in layers}:
            fc_core.sh(["git", "branch", "-D", old], repo, check=False)
    fc_layercache.save(proj, fresh)
    return layers

def layer_note(l, budget):
    """One layer as a line for the log: what it holds, its size, and the generated files kept out of the count."""
    names = [t for t in l["tasks"] if t not in ("groundwork", "learnings")]
    held = (["learnings"] if "learnings" in l["tasks"] else []) + ([f"groundwork x{l['tasks'].count('groundwork')}"] if "groundwork" in l["tasks"] else []) + ([f"task {', '.join(names)}"] if names else [])
    gen = "".join(f"; generated, not counted: {f} ({n} lines)" for f, n in l["generated"].items())
    over = ""
    if l["lines"] > budget:
        over = (f"; over the {budget}-line budget to stay within {l['fold_cap']} PRs" if l.get("fold_cap")
                else f"; over the {budget}-line budget, a {'commit' if l['tasks'] == ['groundwork'] else 'task'} is never split" if len(l["tasks"]) == 1
                else f"; over the {budget}-line budget, groundwork is one layer so it builds" if set(l["tasks"]) == {"groundwork"} else "")
    return f"{' + '.join(held)}: {l['lines']} lines{over}{gen}"
