"""Where a stack's branches stand against each other: the trunk, the task branches and the layers must stand on one base."""
import shlex
import fc_core


def contains(repo, anc, b):
    """True when commit `anc` is an ancestor of (or is) `b`."""
    return fc_core.sh(["git", "merge-base", "--is-ancestor", anc, b], repo, check=False).returncode == 0

def tips(repo, branches):
    """{branch: its tip} for the branches that resolve."""
    out = {b: fc_core.sh(["git", "rev-parse", "--verify", "-q", b], repo, check=False).stdout.strip() for b in branches}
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
