"""The project's stack worktree is one checkout every compose process in the project shares. What checks out, rebases or cherry-picks
there holds it first (stack_hold), so two commands never move it under each other (#514). Imports only lower modules."""
import contextlib, fcntl, functools, json, os, sys, threading, time
from pathlib import Path
import fc_core


STACK_LOCK = threading.RLock()  # parallel tasks share one stack worktree; git there must run one thread at a time

STACK_HOLDS = {}  # lock file -> [depth, open file] while this process holds a project's stack worktree; guarded by STACK_LOCK
HOLD_REMINDER = 60  # seconds between the lines a waiting process says while the holder works
HOLD_QUIET = 0.5  # a wait this short says nothing

def stack_lock_file(proj):
    return (Path(proj) / "results" / "stack.lock").resolve()  # one key for every spelling of the path: two locks on one file would wait on each other

def hold_note(f):
    """Who holds the stack worktree, from the note the holder wrote in its lock file: {} when it has not written one (yet)."""
    try:
        f.seek(0)
        note = json.loads(f.read() or "{}")
        return note if isinstance(note, dict) else {}
    except (OSError, ValueError):
        return {}

@contextlib.contextmanager
def stack_hold(proj, doing="working"):
    """Hold the project's stack worktree (`stackroot`) against every other compose process and every other thread for the block.
    Everything that checks out, rebases or cherry-picks there takes this first: two processes moving one checkout under each
    other fail on git's index.lock or, worse, build a layer on the wrong base. STACK_LOCK only orders the threads of one
    process; this flock orders processes (#514). One waits for the other and says what it waits for, and the kernel drops the
    lock with its process, so a crashed holder strands nothing. A process that holds it takes it again freely: the file is
    locked once, at the outermost hold. `doing` is what the holder tells a waiter it is doing (`registering the stack`)."""
    with STACK_LOCK:
        path = stack_lock_file(proj)
        held = STACK_HOLDS.get(path)
        if held:
            held[0] += 1
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            f = open(path, "a+")
            began = time.time()
            said = began - HOLD_REMINDER + HOLD_QUIET
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.time() - said >= HOLD_REMINDER:
                        note = hold_note(f)
                        who = (f"`compose {note.get('command', '')}` (pid {note['pid']}, since {note.get('since', '?')}) is {note.get('doing', 'working')}"
                               if note.get("pid") else "another compose process is working")
                        so_far = f" ({int(time.time() - began)}s so far)" if time.time() - began >= HOLD_REMINDER else ""
                        fc_core.say(f"stack  wait  {who} in the stack worktree of {Path(proj).name}; waiting for it{so_far}")
                        said = time.time()
                    time.sleep(0.05)
            f.seek(0)
            f.truncate()
            f.write(json.dumps({"pid": os.getpid(), "command": sys.argv[1] if len(sys.argv) > 1 else "", "doing": doing, "since": fc_core.now()}))
            f.flush()
            held = STACK_HOLDS[path] = [1, f]
        try:
            yield
        finally:
            held[0] -= 1
            if held[0] == 0:
                del STACK_HOLDS[path]
                held[1].close()  # closing the file releases the flock

def holding_stack(doing):
    """Decorator for a function of (repo, proj, ...) that runs holding the project's stack worktree (stack_hold)."""
    def wrap(fn):
        @functools.wraps(fn)
        def held(repo, proj, *args, **kw):
            with stack_hold(proj, doing):
                return fn(repo, proj, *args, **kw)
        return held
    return wrap
