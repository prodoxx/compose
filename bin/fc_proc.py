"""Implementer commands in process groups the run can stop: each child starts in its own session, so a stop (Ctrl-C) kills
the whole group, tool children included, and nothing new starts after it. A pause kills one task's groups the same way, and `run` raises
`Paused` in that task's thread. Stdlib only, no fc_ module."""
import contextlib, fcntl, os, shutil, re, signal, subprocess, sys, threading, time

STOP = threading.Event()  # set once the run is stopped


class Stopped(Exception):
    """Raised instead of starting a command after the stop."""


HOOKS = {}  # name -> zero-argument callable stop() calls: herdr agents register their esc and pane close here
RUNNING = set()  # pids of the groups `run` is waiting on
TASK = threading.local()  # a caller sets TASK.id around the commands it wants pausable; a thread without .id is no task
TASK_GROUPS = {}  # task id -> pids of the groups `run` is waiting on for that task
PAUSED = set()  # task ids paused now
KILLED = set()  # pids of groups a pause killed: `run` raises Paused for them even when the task was resumed before it noticed
_LOCK = threading.Lock()  # guards PAUSED and TASK_GROUPS


class Paused(Exception):
    """Raised by `run` in the thread of a paused task, instead of starting a command or after its group was killed."""


def run(cmd, cwd=None, env=None, timeout=None, input=None, keep=None):
    """Like subprocess.run(cmd, capture_output=True, text=True, stdin=DEVNULL), but in a session of its own and tracked in
    RUNNING while it runs. `input` goes in on stdin instead. What the command leaves behind ends with it (settle), unless `keep`
    (a `keep()` context) is given: then it lives until that context ends. Returns a subprocess.CompletedProcess; raises Stopped after the stop, Paused when the calling thread's task (TASK.id) is paused, TimeoutExpired past `timeout`."""
    tid = getattr(TASK, "id", None)
    if STOP.is_set():
        raise Stopped
    if tid is not None and tid in PAUSED:
        raise Paused
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True)
    RUNNING.add(p.pid)
    watch(p.pid)
    with _LOCK:
        KILLED.discard(p.pid)  # a reused pid must not inherit a stale entry
    late = False
    if tid is not None:
        with _LOCK:
            TASK_GROUPS.setdefault(tid, set()).add(p.pid)
            late = tid in PAUSED  # paused between the check above and now: pause_task did not see this group
            if late:
                KILLED.add(p.pid)
    try:
        if tid is not None and late:
            kill_group(p.pid)
        try:
            out, err = p.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            kill_group(p.pid)
            e.stdout, e.stderr = p.communicate()  # what the command printed before it was killed
            if (p.pid in KILLED or (tid is not None and tid in PAUSED)) and not STOP.is_set():
                raise Paused
            raise
        except KeyboardInterrupt:  # Ctrl-C or a SIGINT to this process: the command is part of what is being stopped
            kill_group(p.pid)
            raise
        if p.pid in KILLED or (tid is not None and tid in PAUSED):
            raise Paused
        if STOP.is_set():
            raise Stopped
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)
    finally:
        RUNNING.discard(p.pid)
        if keep is None:
            settle(p.pid)
        else:
            keep.take(p.pid)
        if tid is not None:
            with _LOCK:
                KILLED.discard(p.pid)
                TASK_GROUPS.get(tid, set()).discard(p.pid)


def run_limited(cmd, cwd=None, env=None, timeout=None, keep=None):
    """`run` for a check or a case, where passing the limit is a failure to report, not a crash: the CompletedProcess has exit 124 (as
    `timeout(1)`), the output printed before the kill, and a last stderr line naming the limit. Raises Stopped after the stop."""
    try:
        return run(cmd, cwd=cwd, env=env, timeout=timeout, keep=keep)
    except subprocess.TimeoutExpired as e:
        err = (e.stderr or "") + ("\n" if e.stderr and not e.stderr.endswith("\n") else "") + f"TIMEOUT: did not finish within {timeout}s\n"
        return subprocess.CompletedProcess(cmd, 124, e.stdout or "", err)


def _table():
    """{pid: (ppid, pgid, start)} of every process now, from `ps`; {} when `ps` is not there. The start time (lstart) tells a
    pid reused since apart from the process seen before."""
    try:
        rows = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,lstart="], capture_output=True, text=True, timeout=10).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    return {int(x[0]): (int(x[1]), int(x[2]), x[3].strip()) for x in (row.split(None, 3) for row in rows) if len(x) == 4 and all(y.isdigit() for y in x[:3])}


def outside(table, pid, known=None, leader=True):
    """The processes in `table` ({pid: (ppid, pgid, start)}) that descend from `pid` (only while it still leads its group,
    `leader`) or are, or descend from, one in `known` ({pid: start}) still there with the same start, and sit in a group other
    than `pid`: {pid: start}. A process in `known` that sits in the group of `pid` is no result, but what it started is searched. A server that left the group and whose parent died since hangs under pid 1, so only `known` finds it."""
    kids = {}
    for child, (parent, _, _) in table.items():
        kids.setdefault(parent, []).append(child)
    there = {k: s for k, s in (known or {}).items() if k in table and table[k][2] == s}  # what is in `known` and still the same process
    found = {k: s for k, s in there.items() if table[k][1] != pid}
    todo, seen = ([pid] if leader else []) + list(there), set()
    while todo:
        for child in kids.get(todo.pop(), []):
            if child not in seen and child not in (0, 1):
                seen.add(child); todo.append(child)
                if table[child][1] != pid:
                    found[child] = table[child][2]
    return found


WATCH_EVERY = 1.0  # seconds between two looks at what the commands `run` and `timed` wait on have started
WATCHED = {}  # leader pid -> {pid: start} of what the command started in groups of their own, as last seen
_WATCH = {"thread": None, "lock": threading.Lock()}


def watch(pid):
    """Track what the command leading group `pid` starts outside its group until `settle(pid)`: a test runner's server
    (Playwright's webServer is detached) outlives the runner, and once its parent is gone no process tree leads to it."""
    with _WATCH["lock"]:
        WATCHED[pid] = {}
        if _WATCH["thread"] is None:
            _WATCH["thread"] = threading.Thread(target=_watching, name="fc_proc.watch", daemon=True)
            _WATCH["thread"].start()


def _watching():
    while True:
        with _WATCH["lock"]:
            if not WATCHED:
                _WATCH["thread"] = None
                return
        table = _table()
        with _WATCH["lock"]:
            for pid, known in WATCHED.items():
                known.update(outside(table, pid, known))
        time.sleep(WATCH_EVERY)


def children_outside(pid):
    """Pids of the processes that descend from `pid`, or that its watch saw it start, and sit in a group other than its own:
    a server a test runner starts in a group of its own (Playwright's webServer), which a kill of the group does not reach.
    [] when `ps` is not there."""
    with _WATCH["lock"]:
        known = dict(WATCHED.get(pid, {}))
    return list(outside(_table(), pid, known))


def _signal(pid, sig, group=False):
    """Send `sig` to a process, or to the group `pid` leads; False when it is gone (macOS says EPERM for a group of zombies)."""
    try:
        (os.killpg if group else os.kill)(pid, sig)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def kill_group(pid, proc=None):
    """SIGTERM to the process group `pid` and to what it started in groups of their own, SIGKILL after 5 s to whatever is still
    alive; a group already gone is not an error. `proc` is the Popen of the leader when the caller is its parent: it is reaped
    while this waits, as a zombie leader keeps its group alive on Linux."""
    _end(pid, children_outside(pid), proc)  # found before the signal: once the leader is gone they are reparented and cannot be found


def settle(pid):
    """After the command that led group `pid` ended and was reaped, however it ended: end what it left behind, the rest of its
    group and what its watch saw it start in groups of their own, as kill_group does. A command `run` or `timed` waits on starts
    nothing that outlives it, so a test runner's server does not run on at full CPU for hours. Stops the watch."""
    with _WATCH["lock"]:
        known = WATCHED.pop(pid, {})
    group = _signal(pid, 0, group=True)  # a pid is not reused while its group lives
    if known or group:
        _end(pid, list(outside(_table(), pid, known, leader=group)) if known else [])


class Keep:
    """What commands left behind, held until `end()` instead of ended with each command: see `keep`. Nothing here signals a group by
    its leader's pid, which may be someone else's once the group is gone: every process is held by pid and start time."""

    def __init__(self):
        self._held = []  # [(pid of the command's group, {pid: start} in the group, {pid: start} outside it)]
        self._lock = threading.Lock()

    def take(self, pid):
        """Take over what the command that led group `pid` ended and was reaped, however it ended, left behind, from the watch (which
        stops), and look once more now: the rest of its group, and what it started in groups of their own, at any depth."""
        with _WATCH["lock"]:
            known = WATCHED.pop(pid, {})
        table = _table()
        members = {k: v[2] for k, v in table.items() if v[1] == pid}
        outside_group = outside(table, pid, {**known, **members}, leader=False)
        if members or outside_group:
            with self._lock:
                self._held.append((pid, members, outside_group))

    def end(self):
        """End what was taken, as settle does for one command, SIGKILL after 5 s: what is still the process seen, in the group and
        out of it, and what it started since. Once it was called, calling it again is a no-op."""
        with self._lock:
            held, self._held = self._held, []
        table = _table()
        for pid, members, others in held:
            here = {k: s for k, s in members.items() if k in table and table[k][2] == s}
            _end(pid, list(here) + list(outside(table, pid, {**others, **members}, leader=False)), group=False)


@contextlib.contextmanager
def keep():
    """A `Keep` for `run(..., keep=)`: what the commands run with it started and left running (a browser a driver launched, which a
    check after the driver still needs) lives until the context ends, whatever way, and is ended then; a SIGTERM or SIGHUP, which
    skips that, ends it through HOOKS. One end for several commands."""
    held = Keep()
    name = f"keep {id(held)}"
    HOOKS[name] = held.end
    try:
        yield held
    finally:
        HOOKS.pop(name, None)
        held.end()


def _end(pid, others, proc=None, group=True):
    """SIGTERM to group `pid` (unless `group` is False) and to the processes `others`, SIGKILL after 5 s to whatever is still alive."""
    term = group and _signal(pid, signal.SIGTERM, group=True)
    term = any([_signal(child, signal.SIGTERM) for child in others]) or term
    if not term:
        return
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if proc:
            proc.poll()
        if not any([group and _signal(pid, 0, group=True)] + [_signal(child, 0) for child in others]):  # gone, or only zombies
            return
        time.sleep(0.1)
    for child in others:
        _signal(child, signal.SIGKILL)
    if group:
        _signal(pid, signal.SIGKILL, group=True)


def stop():
    """Set STOP, kill every group in RUNNING, call every hook in HOOKS. The hooks are taken first: a group killed lets the
    thread that waited on it go on, and that thread may take its hook out on its way out, before its own cleanup ends."""
    STOP.set()
    hooks = list(HOOKS.values())
    for pid in list(RUNNING):
        kill_group(pid)
    for hook in hooks:
        hook()


def on_termination(cleanup):
    """Install the SIGTERM and SIGHUP handler (a closed pane, a `timed` limit above this process, a kill): left to die bare the
    CLI skips atexit, so every scratch config it made stays in the temp folder and a command `timed` started runs on without
    it. The handler runs `cleanup`, then stop(), then exits 128 + the signal: no SystemExit, which a run's worker threads would
    hold open until their tasks end."""
    def terminated(sig, _frame):
        cleanup()
        stop()
        os._exit(128 + sig)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, terminated)


def pause_task(tid, hook=None):
    """Pause task `tid`: its later commands raise Paused, every group in TASK_GROUPS[tid] is killed, and HOOKS[hook] is called
    when present (taken first, as stop() does). False when `tid` was already paused."""
    with _LOCK:
        if tid in PAUSED:
            return False
        PAUSED.add(tid)
        pids = list(TASK_GROUPS.get(tid, ()))
        KILLED.update(pids)
    fn = HOOKS.get(hook) if hook else None
    for pid in pids:
        kill_group(pid)
    if fn:
        fn()
    return True


def task_paused(tid):
    """Whether task `tid` is paused."""
    return tid in PAUSED


def resume_task(tid):
    """Let task `tid` start commands again."""
    with _LOCK:
        PAUSED.discard(tid)


def restore_sigint():
    """Make SIGINT stop this process again when it started with SIGINT ignored: a background job of a non-interactive shell, or
    nohup, hands that on, Python then installs no KeyboardInterrupt handler, and every command this process starts inherits the
    ignore (exec keeps it, and resets only a handler), so a `kill -INT` stopped neither the verify nor its suite."""
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)


AWAKE = {}  # pid -> the caffeinate that keeps the Mac awake while that process lives


def keep_awake(pid=None):
    """Keep a Mac awake while `pid` (default: this process) lives: `caffeinate -dims -w <pid>` holds the display, idle, disk and
    (on AC) system-sleep assertions, and ends with that process however it dies, so none leaks. One per pid; returns it, or None
    off macOS, where caffeinate is missing, and under COMPOSE_NO_AWAKE=1. It cannot stop a lid closed on battery (see
    fc_checks.battery_report)."""
    pid = pid or os.getpid()
    held = AWAKE.get(pid)
    if held and held.poll() is None:
        return held
    if sys.platform != "darwin" or not shutil.which("caffeinate") or os.environ.get("COMPOSE_NO_AWAKE"):
        return None
    try:
        AWAKE[pid] = subprocess.Popen(["caffeinate", "-dims", "-w", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return None
    return AWAKE[pid]


SLEPT_MIN = 60  # seconds of sleep that count: a short gap between the two clocks is no more than their read skew


def clock():
    """The wall clock and the awake clock now, for `slept`. time.monotonic() stops while a Mac sleeps (and so does every timeout
    built on it, subprocess's included); time.time() does not."""
    return time.time(), time.monotonic()


def slept(since):
    """Seconds the machine slept since `since` (a `clock()`): the wall time that passed less the awake time. 0 under SLEPT_MIN."""
    wall, awake = since
    gap = (time.time() - wall) - (time.monotonic() - awake)
    return gap if gap >= SLEPT_MIN else 0


def slept_text(seconds):
    return f"the machine slept for {round(seconds / 60)} minutes"


QUICK_SLOTS = 2  # every other command (see `suite`), in lanes of their own so a short run never waits on a suite; COMPOSE_QUICK_SLOTS overrides
SLOT_SAY_AFTER = 1.0  # seconds a wait for a slot stays silent

SCOPED_RE = re.compile(  # a name filter flag | one test file (python, go, ruby, rust, js/ts, jvm, swift; hyphens allowed) | one dotted test module | a name filter on vitest or jest
    r"(?:^|\s)(?:-k|-run|-t|-only|--grep|-g|--filter|--only|--testNamePattern|--tests|--test-name-pattern|-testPathPattern|--testPathPattern)(?:[\s=]|$)"
    r"|(?:^|[\s/='\"])(?:test_[\w-]+\.py|[\w-]+_test\.(?:py|go|rb|rs)|[\w-]+\.(?:test|spec)\.[cm]?[jt]sx?|[\w-]+(?:Test|Tests|Spec)\.(?:java|kt|swift))(?![\w*])"
    r"|(?:^|\s)(?:\w+\.)*test_\w+(?:\.\w+)*(?:\s|$)"
    r"|(?:^|[\s/])(?:vitest|jest)\s+(?:run\s+)?(?:-\S+\s+)*(?!run(?:\s|$))[^\s-]")  # shortcut: a flag's value (`--reporter verbose`) reads as a filter, so that run skips the load gate


SUITE_RE = re.compile(  # a test runner by name | a build tool or package manager asked for its tests or checks
    r"(?:^|[\s/])(?:pytest|py\.test|tox|nox|jest|vitest|mocha|rspec|playwright|cypress|phpunit|ctest)(?:\s|$)"
    r"|\bunittest\b|\btests\.run\b|\bnode\s+(?:\S+\s+)*--test\b"
    r"|\b(?:npm|yarn|pnpm|bun|deno|go|cargo|swift|dotnet|rake|make|mix|mvn|gradlew?|sbt|bazel|xcodebuild|flutter)\b.*?\s(?:test|tests|check|verify|nextest)(?:[\s:]|$)")


def _parts(cmd):
    return [x for x in re.split(r"&&|\|\||;|\n", cmd or "") if x.strip() and not re.match(r"\s*(?:cd|export|source|\.|set|echo)\s", x)]


def scoped(cmd):
    """Whether the shell line `cmd` runs a slice of the tests, not a suite: a name filter (`-k`, `-run`, `--grep`, `-t`, ...), one
    test file, or one test module. A line of several commands is scoped only when each one past a `cd`, `export` or `source` is."""
    parts = _parts(cmd)
    return bool(parts) and all(SCOPED_RE.search(x) for x in parts)


def suite(cmd):
    """Whether the shell line `cmd` runs a whole test suite: a test runner or a `test`/`check` target of a build tool, with no
    filter or file on it. Only a suite takes a suite slot (suite_slots); anything else (`--help`, `uv sync`, a scoped run) is short or
    bounded by the caller and takes a quick lane (QUICK_SLOTS), so it never queues behind other teams' suites."""
    return any(SUITE_RE.search(x) and not SCOPED_RE.search(x) for x in _parts(cmd))


def suite_slots():
    """How many full-suite `timed` commands run at once on this machine: one full suite at a time, unless COMPOSE_TEST_SLOTS says more."""
    return max(1, int(os.environ.get("COMPOSE_TEST_SLOTS") or 1))


@contextlib.contextmanager
def slot(say=None, quick=False):
    """One of suite_slots() machine-wide slots (lock files under ~/.compose/test-slots), held while a timed command runs: five teammates
    each running a suite at once leave the machine doing little else. A `quick` command (anything but a `suite`) takes one of QUICK_SLOTS
    in a lane of its own (files `q0`, `q1`, ...), so it waits only on other quick runs; the two lanes together bound the load.
    Yields the slot's number, which goes in the command's env as COMPOSE_TEST_SLOT so a compose it runs takes none: a suite under
    a slot runs compose itself, and with one slot its timed commands would wait on their parent for ever; a process already
    under one yields that. `say` gets one line once the wait passes SLOT_SAY_AFTER. The lock goes with the process, so a killed
    command frees its slot."""
    held = os.environ.get("COMPOSE_TEST_SLOT")
    if held:
        yield held
        return
    n = max(1, int(os.environ.get("COMPOSE_QUICK_SLOTS") or QUICK_SLOTS)) if quick else suite_slots()
    prefix = "q" if quick else ""
    d = os.path.join(os.path.expanduser("~"), ".compose", "test-slots")
    os.makedirs(d, exist_ok=True)
    fds = [os.open(os.path.join(d, f"{prefix}{i}"), os.O_RDWR | os.O_CREAT, 0o644) for i in range(n)]
    t0, said = time.monotonic(), False
    try:
        while True:
            for i, fd in enumerate(fds):
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    continue
                yield f"{prefix}{i}"
                return
            if say and not said and time.monotonic() - t0 >= SLOT_SAY_AFTER:
                say(f"waiting for a {'quick-run' if quick else 'test'} slot: {n} {'quick ' if quick else ''}timed command{'s' if n > 1 else ''} already run on this machine")
                said = True
            time.sleep(0.2)
    finally:
        for fd in fds:
            os.close(fd)  # closing releases the lock

def nice_floor(pid=None, floor=10):
    """Raise the niceness of this process (pid None or 0) or another to at least floor; a higher niceness is never lowered.
    Returns the niceness the process has afterwards, or None on OSError (the process is gone or not ours)."""
    pid = pid or 0
    try:
        if os.getpriority(os.PRIO_PROCESS, pid) < floor:
            os.setpriority(os.PRIO_PROCESS, pid, floor)
        return os.getpriority(os.PRIO_PROCESS, pid)
    except OSError:
        return None
