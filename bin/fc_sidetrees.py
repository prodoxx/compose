"""The extra worktrees a verify works in side by side: a layer's checks, an e2e shard and a fixer each stand in one of their own, so
none of them switches or writes the checkout another reads. Imports only lower modules."""
from pathlib import Path
import fc_core, fc_worktree


def lease(repo, proj, at, n):
    """Up to `n` more worktrees like the CLI's own (fc_worktree.stack_worktree: its installs, env files and `.compose`), detached at
    `at`, kept by role `verify-N` so the next call finds the same ones. Fewer when the treehouse pool has no slot left, which is
    said once; [] is the caller's sign to work in the one worktree it has. `release` hands them back when the command ends."""
    out = []
    for i in range(1, n + 1):
        role = f"verify-{i}"
        if fc_worktree.use_treehouse() and not fc_worktree.slots(proj).get(role) and (why := fc_worktree.pool_shortfall(repo, 1)):
            fc_core.say(f"verify worktrees  {len(out)} of {n}: {why}")
            break
        out.append(fc_worktree.stack_worktree(repo, proj, at, role))
    return out


def at(wt, rev):
    """Stand the side worktree `wt` on `rev`, detached and clean: what an earlier holder left in tracked files goes, ignored files (the installs) stay."""
    fc_core.sh(["git", "checkout", "-q", "--force", "--detach", rev], wt)
    fc_core.sh(["git", "clean", "-fdq"], wt)
    return wt


def release(repo, proj):
    """Hand `lease`'s slots back to the treehouse pool, installs kept, so a project holds them only while its verify runs. A plain
    git worktree stays for the next verify (`compose clean` removes it)."""
    if not fc_worktree.use_treehouse():
        return
    for role, path in list(fc_worktree.slots(proj).items()):
        if role.startswith("verify-"):
            with fc_worktree.STACK_LOCK:
                if (Path(path) / ".git").exists():
                    fc_worktree.park_slot(Path(path), fc_worktree.default_branch(repo) or "HEAD")
                    fc_worktree.release_slot(repo, path)
                fc_worktree.slots(proj, {role: None})
