"""The extra worktrees a verify works in side by side: a layer's checks, an e2e shard and a fixer each stand in one of their own, so
none of them switches or writes the checkout another reads. Imports only lower modules."""
import subprocess
from pathlib import Path
import fc_core, fc_installs, fc_stackhold, fc_worktree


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
    """Stand the side worktree `wt` on `rev`, detached and clean: what an earlier holder left in tracked files goes, ignored files (the installs) stay,
    but not the tool caches inside them (fc_installs.clear_caches)."""
    fc_core.sh(["git", "checkout", "-q", "--force", "--detach", rev], wt)
    fc_core.sh(["git", "clean", "-fdq"], wt)
    fc_installs.clear_caches(wt)
    return wt


def patch(wt, files):
    """What the side worktree `wt` changed in `files` since its HEAD, as one patch (new, deleted and binary files too), to carry to another checkout."""
    fc_core.sh(["git", "--literal-pathspecs", "add", "-A", "--", *files], wt)
    return fc_core.sh(["git", "--literal-pathspecs", "diff", "--cached", "--binary", "HEAD", "--", *files], wt).stdout


def apply(root, text):
    """Apply `patch`'s text to the checkout `root` and its index, whole or not at all: "" when it went in, else git's reason (it
    touches lines another patch already changed, or a file `root` holds changed). Nothing is left half applied."""
    p = subprocess.run(["git", "apply", "--index", "--whitespace=nowarn", "-"], cwd=root, input=text, capture_output=True, text=True)
    return "" if p.returncode == 0 else (p.stderr or p.stdout).strip()[-300:] or "git apply failed"


def release(repo, proj):
    """Hand `lease`'s slots back to the treehouse pool, installs kept, so a project holds them only while its verify runs. A plain
    git worktree stays for the next verify (`compose clean` removes it). Every slot is tried whatever happened to the one before it,
    and this never raises: it runs in the finally of a command that is ending with its own verdict, which an error here must not
    replace. A slot that cannot be handed back is said and stays recorded and leased, so the next `lease` finds it and `at` stands it clean."""
    if not fc_worktree.use_treehouse():
        return
    for role, path in list(fc_worktree.slots(proj).items()):
        if role.startswith("verify-"):
            try:
                with fc_stackhold.STACK_LOCK:
                    if (Path(path) / ".git").exists():
                        fc_worktree.park_slot(Path(path), fc_worktree.default_branch(repo) or "HEAD")
                        fc_worktree.release_slot(repo, path)
                    fc_worktree.slots(proj, {role: None})
            except Exception as e:
                fc_core.say(f"verify worktree {path} not handed back, it stays leased: {' '.join(str(e).split())[:300]}")
