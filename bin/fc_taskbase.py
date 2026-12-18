"""The base a task's test writer starts from and its tests are collected onto: the one its implementer builds on (#567)."""
import contextlib, json, time
import fc_core, fc_tasks, fc_herdr, fc_worktree, fc_stackhold, fc_layers


SLOT_POLL, SLOT_WAIT = 30, 2 * 3600  # seconds between looks at a full treehouse pool, and before a run gives up waiting for a slot

def wait_for_slot(repo, proj):
    """A run in progress cannot be restarted for want of the stack worktree's slot while other projects hold the pool, so it waits for one
    (SLOT_WAIT at most; stack_worktree then stops with the holders named, as everywhere else) instead of exiting (#599)."""
    end = time.time() + SLOT_WAIT
    while fc_worktree.use_treehouse() and not fc_worktree.slots(proj).get("stackroot") and (why := fc_worktree.pool_shortfall(repo, 1)) and time.time() < end:
        fc_core.say(f"waits      {proj.name} stack worktree: {why}; looking again in {SLOT_POLL}s")
        time.sleep(SLOT_POLL)

def task_base(repo, proj, meta):
    """The branch a task builds on. A task whose `after:` names unmerged task branches stacks on top of them (they must form one
    chain, so each PR shows only its own layer); otherwise it builds on HEAD like any independent task. An already_green dependency
    has no layer: its code is its own `after:` tasks' code, so those stand in for it."""
    after_of = lambda m: [x.strip() for x in str(m.get("after") or "").split(",") if x.strip()]
    after, seen = after_of(meta), set()
    head = fc_core.sh(["git", "rev-parse", "HEAD"], repo).stdout.strip()
    unmerged = []
    while after:
        dep = after.pop(0)
        if dep in seen:
            continue
        seen.add(dep)
        b = fc_worktree.task_branch(repo, proj, dep)
        if fc_core.sh(["git", "rev-parse", "--verify", "-q", b], repo, check=False).returncode != 0:
            res = proj / "results" / f"{dep}.json"
            if res.exists() and json.loads(res.read_text()).get("status") == "already_green":
                after += [d for m in fc_tasks.load_tasks(proj) if m["id"] == dep for d in after_of(m)]
            continue  # no branch: the dependency was merged (or never ran, which `run` refuses earlier)
        if fc_core.sh(["git", "merge-base", "--is-ancestor", b, head], repo, check=False).returncode != 0:
            unmerged.append(b)
    if not unmerged:
        return "HEAD", head
    # The project is one stack: linearize through the last dependency only; a layer above may sit on one being rebuilt now
    trunk = fc_core.current_branch(repo)
    wait_for_slot(repo, proj)
    with fc_stackhold.stack_hold(proj, "chaining a task onto the layers it follows"):  # read the base before another task's linearize rewrites it
        chain = fc_layers.linearize(repo, proj, trunk, fc_worktree.stack_worktree(repo, proj, trunk), through=unmerged)
        missing = [b for b in unmerged if b not in chain]
        if missing:
            raise RuntimeError(f"after: {', '.join(missing)} could not be chained: {fc_layers.STACK_STOP or 'rebase conflict'}")
        # Base on the highest dependency, not the chain top: layers ordered after this task must stay above it in history.
        base = max(unmerged, key=chain.index)
        return base, fc_core.sh(["git", "rev-parse", base], repo).stdout.strip()

def test_base(proj, meta):
    """(name, sha) of the base a task's test writer starts from and its commits are collected onto: the one its implementer builds
    on (task_base), the tip of its highest unmerged `after:` layer, else the project branch ("HEAD"). A writer cut from
    the project branch could not see the code or the test its layer added (#567)."""
    return task_base(fc_herdr.project_worktree(proj), proj, meta)

def base_name(proj, meta):
    """The name of the task's base (test_base), "HEAD" when its layers do not chain: the writer's start says so."""
    try:
        return test_base(proj, meta)[0]
    except RuntimeError:
        return "HEAD"

def on_base(proj, meta, path):
    """Whether `path` is in the base of the task (test_base): a protected test only its unmerged `after:` layer holds counts as written."""
    try:
        return fc_core.sh(["git", "cat-file", "-e", f"{test_base(proj, meta)[1]}:{path}"], fc_herdr.project_worktree(proj), check=False).returncode == 0
    except RuntimeError:  # its layers do not chain: run says so when it starts the task
        return False

@contextlib.contextmanager
def picking_in(proj, wt, at):
    """The worktree a writer's commits are cherry-picked in: the project's own for `at` "HEAD", else the stack worktree with the
    layer `at` checked out, so the commit lands on the layer the task builds on, where its implementer picks it up (task_base)."""
    if at == "HEAD":
        yield wt
        return
    trunk = fc_core.current_branch(wt)
    with fc_stackhold.stack_hold(proj, "collecting a test onto the layer its task builds on"):
        sw = fc_worktree.stack_worktree(wt, proj, trunk)
        if held := fc_layers.held_stop(wt, sw, at):
            raise RuntimeError(held)
        fc_core.sh(["git", "checkout", "-q", at], sw)
        try:
            yield sw
        finally:
            fc_core.sh(["git", "checkout", "-q", "--detach", trunk], sw, check=False)

def pick(proj, wt, at, commits):
    """Cherry-pick `commits` onto `at` (see picking_in). None when all landed; else (sha, git's output) of the one that conflicted,
    or ("", why) when the layer cannot be checked out (another worktree holds it)."""
    try:
        with picking_in(proj, wt, at) as cw:
            for c in commits:
                p = fc_core.sh(["git", "cherry-pick", "--allow-empty", c], cw, check=False)
                if p.returncode:
                    fc_core.sh(["git", "cherry-pick", "--abort"], cw, check=False)
                    return c, p.stdout + p.stderr
    except RuntimeError as e:
        return "", str(e)
