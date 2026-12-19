"""Where a stack's branches stand against each other: the trunk, the task branches and the layers must stand on one base."""
import json, shlex
from pathlib import Path
import fc_core, fc_layercache, fc_worktree, fc_layers


def contains(repo, anc, b):
    """True when commit `anc` is an ancestor of (or is) `b`."""
    return fc_core.sh(["git", "merge-base", "--is-ancestor", anc, b], repo, check=False).returncode == 0

def tips(repo, branches):
    """{branch: its tip} for the branches that resolve."""
    out = fc_layercache.heads(repo, branches)  # a local branch is found with the rest in one call (#584); a ref of another kind is asked for alone
    out.update({b: fc_core.sh(["git", "rev-parse", "--verify", "-q", b], repo, check=False).stdout.strip() for b in branches if b not in out})
    return {b: t for b, t in out.items() if t}

def put_back(repo, old):
    """Set the branches of `old` ({branch: tip}) back at those tips, and return the ones that had moved. A stack step that stops
    leaves nothing it rewrote on the way (#537)."""
    moved = [b for b, t in old.items() if fc_core.sh(["git", "rev-parse", b], repo, check=False).stdout.strip() != t]
    for b in moved:
        fc_core.sh(["git", "update-ref", "-m", "compose: the stack step stopped, branch put back", f"refs/heads/{b}", old[b]], repo)
    return moved

def on_newer_base(repo, trunk, built, order):
    """The branches of `order` that stand on commits of `built` (the ref the layers are cut on) that `trunk` lacks: a task rebuilt on a
    base that moved on. The chain rebases onto the trunk, so it would copy those commits as the task's own, and the layers (cut on
    `built`) would then conflict on them (#537)."""
    out = []
    if contains(repo, built, trunk):  # `built` is in the trunk, so is every base a branch shares with it: no branch need ask (#584)
        return out
    for b in order:
        shared = fc_core.sh(["git", "merge-base", b, built], repo, check=False).stdout.strip()
        if shared and not contains(repo, shared, trunk):
            out.append(b)
    return out

def advance_trunk(repo, trunk, to):
    """Move the project branch forward to `to`: `reset --keep` in the checkout that stands on it (the user's changes stay), else the
    branch itself. "" when it moved, else what git said."""
    if fc_core.current_branch(repo) == trunk:
        r = fc_core.sh(["git", "reset", "-q", "--keep", to], repo, check=False)
    else:
        r = fc_core.sh(["git", "branch", "-f", trunk, to], repo, check=False)
    return ((r.stderr or r.stdout).strip()[-200:] or "git refused") if r.returncode else ""

def one_base(repo, trunk, built, order):
    """"" when the task branches and the layers cut on `built` stand on one base, else why not, after nothing changed. A task branch
    that stands on commits of `built` the trunk lacks: when the trunk is behind `built` and has no commits of its own it moves forward
    (said), else the stop names the command that rebases it (#537)."""
    lead = on_newer_base(repo, trunk, built, order)
    if not lead:
        return ""
    names = ", ".join(lead)
    if not contains(repo, trunk, built):
        here = fc_core.current_branch(repo) == trunk
        return (f"{names} stand on {built}, which {trunk} lacks, and {trunk} has commits of its own, so the chain and the layers would stand on two bases; "
                f"nothing was changed. Rebase {trunk} onto {built} (`git -C {shlex.quote(str(repo))} rebase {built}{'' if here else ' ' + trunk}`), then re-run")
    if why := advance_trunk(repo, trunk, built):
        return (f"{names} stand on {built}, which {trunk} lacks, and {trunk} cannot move onto it ({why}); nothing was changed. "
                f"Move it with `git -C {shlex.quote(str(repo))} reset --keep {built}`, then re-run")
    fc_core.say(f"stack  moved  {trunk} onto {built}: {names} stand on it, so the chain and the layers now stand on one base")
    return ""

# ---------- what compose built and pushed, so a change made outside it is seen ----------

def recorded(proj):
    """{layer branch: {"built": the tip compose built it at, "tasks": its task ids, "pushed": the head compose last pushed}}."""
    f = Path(proj) / "layer-heads.json"
    return json.loads(f.read_text()) if f.exists() else {}

def write(proj, rec):
    fc_core.atomic_write(Path(proj) / "layer-heads.json", json.dumps(rec, indent=2))

def record_built(repo, proj, layers):
    """Remember each layer's tip once its branch is built, with the head last pushed kept. Nothing else moves a layer branch but
    compose: a tip that differs from this is a change somebody made (#548)."""
    old, now = recorded(proj), tips(repo, [l["branch"] for l in layers])
    write(proj, {l["branch"]: {"built": now[l["branch"]], "tasks": [t for t in l.get("tasks", []) if t not in ("groundwork", "learnings")],
                               **({"pushed": old[l["branch"]]["pushed"]} if old.get(l["branch"], {}).get("pushed") else {})} for l in layers if l["branch"] in now})

def accept(repo, proj, branches):
    """The tips of `branches` are compose's own now (a land rebased them): record them as built."""
    rec = recorded(proj)
    for b, t in tips(repo, [b for b in branches if b in rec]).items():
        rec[b]["built"] = t
    write(proj, rec)

def layer_edits(repo, proj):
    """Why the layers must not be rebuilt now, or "": a layer branch whose tip is not the one compose built holds work that the rebuild
    (`git branch -f` from the task branches) would delete. A commit made on it (SKILL.md used to say to put a small fix there) is named
    with the task branch it belongs on; a layer rewritten by hand is named as such and points to `compose stack --adopt`. Nothing is
    changed (#548)."""
    rec = recorded(proj)
    for i, b in enumerate(fc_layers.layer_branches(repo, proj), 1):
        r, tip = rec.get(b), tips(repo, [b]).get(b)
        if not r or not tip or tip == r["built"]:
            continue
        undo = f"git branch -f {b} {r['built']}"
        if contains(repo, r["built"], tip):
            home = fc_worktree.task_branch(repo, proj, r["tasks"][-1]) if r["tasks"] else fc_core.project_branch(proj)
            # a commit the task branch holds already (cherry-picked there, as this stop says) is accounted for: the rebuild brings it back
            span = [f"{home}...{tip}", f"^{r['built']}", "--cherry-pick", "--right-only"] if tips(repo, [home]) else [f"{r['built']}..{tip}"]
            made = fc_core.sh(["git", "log", "--reverse", "--no-merges", "--format=%h %s", *span], repo).stdout.strip().splitlines()
            if not made:
                continue
            many = len(made) > 1
            return (f"layer {i} ({b}) holds {len(made)} commit{'s' * many} compose did not build ({'; '.join(made)}): the layers are rebuilt from the task "
                    f"branches, so a rebuild would delete {'them' if many else 'it'}. Nothing was changed. Put {'them' if many else 'it'} on the task branch "
                    f"{'they come' if many else 'it comes'} from: "
                    f"`git switch {home} && git cherry-pick {' '.join(m.split()[0] for m in made)}`, then re-run (`{undo}` drops {'them' if many else 'it'})")
        return (f"layer {i} ({b}) was rewritten since compose built it at {r['built'][:9]} (it holds {tip[:9]}, which does not contain it): a rebuild from the task "
                f"branches would replace it. Nothing was changed. `compose stack --adopt` makes the task branches and the project branch follow the layers; or put the built tip back with `{undo}`")
    return ""

def record_pushed(repo, proj, branches):
    """Remember that compose pushed each of `branches` at its tip: a head GitHub holds later that is not this one was pushed by someone else (#547)."""
    rec = recorded(proj)
    for b, t in tips(repo, [b for b in branches if b in rec]).items():
        rec[b]["pushed"] = t
    write(proj, rec)

def adopted(repo, proj, layers, pushed=None):
    """Record the layers [(branch, task ids)] as compose's own after an adopt: built at their tips, and pushed at `pushed` (their heads) when they came from origin."""
    rec, now = recorded(proj), tips(repo, [b for b, _ in layers])
    for i, (b, ids) in enumerate(layers):
        rec[b] = {**rec.get(b, {}), "built": now[b], "tasks": ids, **({"pushed": pushed[i]} if pushed else {})}
    write(proj, rec)

def follow_pushed(repo, proj):
    """The layers GitHub holds at the very tip compose built, pushed by hand (`git push origin <layer>`), are recorded as pushed: the base
    they stand on (pushed_base) and the stop over a head someone else pushed (pushed_over) read that record, which only a submit wrote (#624).
    Returns the branches recorded. One `git ls-remote`, only when a layer's tip is not its recorded push; offline it records nothing."""
    rec = recorded(proj)
    now = tips(repo, [b for b in fc_layers.layer_branches(repo, proj) if b in rec])
    open_ = [b for b, t in now.items() if rec[b].get("pushed") != t and rec[b]["built"] == t]  # a tip compose did not build is layer_edits' to stop
    ls = fc_core.sh(["git", "ls-remote", "origin", *[f"refs/heads/{b}" for b in open_]], repo, check=False) if open_ else None
    if not ls or ls.returncode:
        return []
    held = dict(reversed(l.split("\t")) for l in ls.stdout.splitlines() if "\t" in l)
    same = [b for b in open_ if held.get(f"refs/heads/{b}") == now[b]]
    if same:
        record_pushed(repo, proj, same)
    return same

def pushed_base(repo, proj, upstream):
    """The commit the lowest pushed layer was cut from (where it forks from `upstream`), or "" when no layer was pushed: the base the stack
    stands on on GitHub, which a rebuild keeps while the local base is behind its upstream (#602)."""
    rec = recorded(proj)
    for b in fc_layers.layer_branches(repo, proj):
        if rec.get(b, {}).get("pushed") and (tip := tips(repo, [b]).get(b)):
            return fc_core.sh(["git", "merge-base", tip, upstream], repo, check=False).stdout.strip()
    return ""

def only_on(repo, tip, head, base):
    """The commits `head` holds that `tip` has no copy of by patch (so a rebase onto another base is none) and that `base` lacks, as "sha subject"
    lines, oldest first; None when git cannot say (the commit is not here)."""
    r = fc_core.sh(["git", "log", "--reverse", "--no-merges", "--cherry-pick", "--right-only", "--format=%h %s", f"{tip}...{head}", f"^{base}"], repo, check=False)
    return r.stdout.strip().splitlines() if r.returncode == 0 else None

def fetch_heads(repo, branches):
    """Fetch the heads of `branches` from origin into their remote-tracking refs; True when it worked."""
    return fc_core.sh(["git", "fetch", "-q", "origin", *[f"+refs/heads/{b}:refs/remotes/origin/{b}" for b in branches]], repo, check=False).returncode == 0

def foreign_push(repo, proj, b, head, tip, base):
    """"" when layer `b` at `tip` can go over the `head` GitHub holds without losing anything: compose pushed that head, or `tip` holds a
    copy of every commit in it. Else what is there, as a sentence: someone pushed it, with these commits (#547)."""
    pushed = recorded(proj).get(b, {}).get("pushed")
    if pushed == head:
        return ""
    lost = only_on(repo, tip, head, base) if fetch_heads(repo, [b]) else None
    if lost == []:
        return ""
    said = f"{len(lost)} commit{'s' * (len(lost) > 1)} ({'; '.join(lost[:5])}) that the layer has no copy of" if lost else "commits this repository cannot read"
    return f"({b}): GitHub holds {head[:9]}, not the {pushed[:9] + ' compose pushed' if pushed else 'push compose recorded (none)'}; someone pushed it, with {said}"

FOLLOW = "`compose stack --adopt origin` makes the task branches and the project branch follow what is on GitHub"

def pushed_over(repo, proj, base):
    """Why a stack must not be rebuilt now, or "": a layer GitHub holds at another head than compose pushed, with commits the local layer has no copy of
    (rebased by hand, or committed on its PR). One `git ls-remote`; offline, or with no push recorded, it says nothing: the submit checks again (#547)."""
    rec = {b: r["pushed"] for b, r in recorded(proj).items() if r.get("pushed")}
    ls = fc_core.sh(["git", "ls-remote", "origin", *[f"refs/heads/{b}" for b in rec]], repo, check=False) if rec else None
    if not ls or ls.returncode:
        return ""
    now = dict(reversed(l.split("\t")) for l in ls.stdout.splitlines() if "\t" in l)
    for i, b in enumerate(fc_layers.layer_branches(repo, proj), 1):
        head = now.get(f"refs/heads/{b}")
        if b in rec and head not in (None, rec[b]) and (why := foreign_push(repo, proj, b, head, tips(repo, [b])[b], base)):
            return f"layer {i} {why}. Nothing was changed; a rebuild and push would replace it. {FOLLOW}; `--overwrite` rebuilds and pushes over it"
    return ""
