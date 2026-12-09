"""`compose stack --adopt`: make the task branches and the project branch follow layers that were rebased by hand (#540, #547)."""
import time
import fc_core, fc_stackhold, fc_worktree, fc_layers, fc_drift, fc_stack

def copies(repo, base, head, sources):
    """({source commit: its copy in `base..head`}, [the sources with none]). A rebase keeps a commit's author and author date; a few
    commits share a date, so the subject breaks a tie and the order breaks the rest (the n-th source of a key takes the n-th copy)."""
    fmt = "--format=%H%x09%ae%x09%at%x09%s"
    held = {}
    for l in fc_core.sh(["git", "log", "--reverse", "--no-merges", fmt, f"{base}..{head}"], repo).stdout.splitlines():
        h, ae, at, subject = l.split("\t", 3)
        held.setdefault((ae, at), []).append((h, subject))
    out, missing, used = {}, [], set()
    inside = {h for hs in held.values() for h, _ in hs}
    for c in sources:
        if c in inside:  # already a commit of the layers (the project branch was set onto them): its own copy, and it takes no other's
            out[c] = c
            continue
        _, ae, at, subject = fc_core.sh(["git", "log", "-1", fmt, c], repo).stdout.strip().split("\t", 3)
        free = [(h, s) for h, s in held.get((ae, at), []) if h not in used]
        pick = next((h for h, s in free if s == subject), free[0][0] if free else "")
        if pick:
            used.add(pick)
            out[c] = pick
        else:
            missing.append(c)
    return out, missing

def own_commits(repo, chain, trunk):
    """[(branch, its own commits, oldest first)] for the task branches of `chain`, bottom first: what each adds over the one below it,
    the first over the project branch."""
    out, prev = [], trunk
    for b in chain:
        shared = fc_core.sh(["git", "merge-base", prev, b], repo, check=False).stdout.strip()
        out.append((b, fc_core.sh(["git", "rev-list", "--reverse", "--no-merges", f"{shared}..{b}"], repo).stdout.split() if shared else []))
        prev = b
    return out

def plan(repo, proj, trunk, names, heads):
    """(why not, {branch: where it goes}, base, [task ids of each layer]): the moves that make the task branches follow `heads`, the layers
    bottom first, or why there are none. A task branch goes to the copy of its last commit; the last task of a layer goes to the layer's
    head, so a commit made on its PR is kept. A task none of whose commits has a copy is not in a layer yet and stays (the next stack or
    run rebases it); one with only some is a failure, as is a commit of the project branch with none."""
    for i in range(1, len(heads)):
        if not fc_drift.contains(repo, heads[i - 1], heads[i]):
            return f"layer {i + 1} ({names[i]}) does not hold layer {i} ({names[i - 1]}), so they are not one chain", {}, "", []
    below = fc_stack.layers_on(repo, proj, trunk)
    base = fc_core.sh(["git", "merge-base", below, heads[0]], repo, check=False).stdout.strip()
    if not base:
        return f"layer 1 ({names[0]}) shares no commit with {below}", {}, "", []
    tasks = own_commits(repo, fc_worktree.stack_order(repo, proj), trunk)
    mine = fc_core.sh(["git", "rev-list", "--reverse", "--no-merges", f"{below}..{trunk}"], repo).stdout.split()
    found, missing = copies(repo, base, heads[-1], [*mine, *(c for _, cs in tasks for c in cs)])
    placed = max((i for i, (_, cs) in enumerate(tasks) if any(c in found for c in cs)), default=-1)  # the tasks above the highest one with a copy are new
    broken = [c for c in missing if c in mine] + [c for i, (_, cs) in enumerate(tasks) for c in cs if c not in found and (i < placed or any(x in found for x in cs))]
    if broken:
        said = "; ".join(fc_core.sh(["git", "show", "-s", "--format=%h %s", c], repo).stdout.strip() for c in broken[:5])
        return (f"{len(broken)} commit{'s' * (len(broken) > 1)} of the project {'have' if len(broken) > 1 else 'has'} no copy in the layers (same author and date): {said}. "
                "A commit dropped or squashed by hand has to be put back, or its task rebuilt"), {}, "", []
    order = {c: i for i, c in enumerate(fc_core.sh(["git", "rev-list", "--reverse", f"{base}..{heads[-1]}"], repo).stdout.split())}
    goes, last, in_layer = {}, {}, [[] for _ in heads]  # last: layer index -> the task branch whose last commit is highest in it
    for b, cs in tasks:
        if cs and cs[-1] in found:
            goes[b] = c = found[cs[-1]]
            j = next(j for j, h in enumerate(heads) if fc_drift.contains(repo, c, h))
            in_layer[j].append(b)
            if j not in last or order[c] > order[goes[last[j]]]:
                last[j] = b
    goes.update({b: heads[j] for j, b in last.items()})
    prefix = fc_worktree.task_prefix(repo, proj)
    return "", goes, base, [[b.removeprefix(prefix) for b in bs] for bs in in_layer]

def adopt(repo, proj, trunk, source="local"):
    """Move the task branches and the project branch (and, from origin, the layers) onto layers that were rebased by hand. "" when it
    did, else why it moved nothing (all or nothing). `source` `local`: the layer branches as they stand here; `origin`: the heads of
    the layers' PRs, fetched. The layers must form one chain on the review base, and every task commit needs a copy in it (same author and
    author date). The old tips stay under refs/compose/adopted/<project>/<time>/ for undo."""
    with fc_stackhold.stack_hold(proj, "adopting the layers"):
        names = fc_layers.layer_branches(repo, proj)
        if not names:
            return "there are no layers to adopt: `compose stack` builds them"
        refs = [f"origin/{b}" for b in names] if source == "origin" else names
        if source == "origin":
            r = fc_core.sh(["git", "fetch", "-q", "origin", *[f"+refs/heads/{b}:refs/remotes/{x}" for b, x in zip(names, refs)]], repo, check=False)
            if r.returncode:
                return f"origin does not hold every layer ({(r.stderr or r.stdout).strip()[-200:]}); nothing was moved"
        now = fc_drift.tips(repo, refs)
        heads = [now[x] for x in refs]
        why, goes, base, ids = plan(repo, proj, trunk, names, heads)
        if why:
            return f"{why}; nothing was moved"
        moves = {trunk: base, **goes, **(dict(zip(names, heads)) if source == "origin" else {})}  # the project branch first: it is the one git can refuse
        if busy := [f"{b} is checked out at {p}" for b in goes if (p := fc_worktree.branch_holder(repo, b, repo))]:
            return f"{'; '.join(busy)}: free it first; nothing was moved"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for b, old in fc_drift.tips(repo, list(moves)).items():
            if old != moves[b]:
                fc_core.sh(["git", "update-ref", f"refs/compose/adopted/{proj.name}/{stamp}/{b}", old], repo)
        for b, to in moves.items():
            if b == trunk and fc_core.current_branch(repo) == trunk:
                if why := fc_drift.advance_trunk(repo, trunk, to):
                    return f"{trunk} cannot move onto {to[:9]} ({why}); `git -C {repo} reset --keep {to}` does it. Nothing else was moved"
            else:
                fc_core.sh(["git", "update-ref", "-m", "compose stack --adopt", f"refs/heads/{b}", to], repo)
        fc_drift.adopted(repo, proj, list(zip(names, ids)), heads if source == "origin" else None)
        fc_core.say(f"stack  adopt  {len(goes)} task branches and {trunk} follow {len(names)} layers ({source}); the old tips are under refs/compose/adopted/{proj.name}/{stamp}/")
        return ""
