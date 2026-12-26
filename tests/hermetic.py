"""Imported first by every test module: no test, and no CLI it runs, sees the real home.

On import the process gets a temp HOME and COMPOSE_CONFIG and loses the key variables and the caller's test slot, so paths
the bin modules compute at import land there; each test then runs with its own fresh temp HOME (see temp_home) and COMPOSE_CONFIG, and its environment is restored after.
A test that still changes the real ~/.compose files that hold keys or config (created, written, moved or deleted, from the test
process or any subprocess) fails, naming the files, never their content.
Nor does a test reach the real machine: `lsof`, `herdr` and `git` on PATH are fakes (see guard_dir). The fake lsof answers only for
a port the call names, from the machine's socket table (netstat), so it never walks the machine's processes; the fake herdr answers its version and integration status and fails
the test that ran any other call, naming it. Compose has no end-to-end tests: the fake git answers only its version and fails the test
that ran any other call, so a test mocks the function that asks git instead of building a repository.
And no test ends a process: a signal sent from a test process, by the test or by the code it calls, is refused and fails the test (see _no_signal).
Nor does a test process reach the network: a connection that leaves this machine is refused (see _no_network)."""
import atexit, hashlib, json, os, pwd, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

# No test ends a process. A pid a test made up, read from a file or found by a pattern can belong to anything the developer runs, and
# a wrong one has ended their applications. So os.kill and os.killpg refuse here: signal 0 only asks whether a process is there, and
# subprocess.run's own end of a child that outlived its timeout is the one sender left. A test of code that ends a process stands
# in for the call (mock.patch.object(os, "kill")) and checks what it was asked to send; live_process is a process that needs no signal.
_signals = {"kill": os.kill, "killpg": os.killpg}


def _no_signal(name):
    def refuse(pid, sig):
        f = sys._getframe(1)
        while f and not (f.f_code.co_filename == subprocess.__file__ and f.f_code.co_name == "run"):
            f = f.f_back
        if sig == 0 or f:
            return _signals[name](pid, sig)
        raise AssertionError(f"this test would send signal {int(sig)} to {'group' if name == 'killpg' else 'pid'} {pid}: no test ends a process, "
                             "so stand in for the call that does (tests/hermetic.py)")
    return refuse


os.kill, os.killpg = _no_signal("kill"), _no_signal("killpg")


def _no_network(event, args):
    """Refuse a connection that leaves this machine, and the name lookup before it, which is where the host still has its name.
    An audit hook sees every socket of the process, whichever library opened it; one started by a subprocess is not seen."""
    if event == "socket.getaddrinfo":
        host = args[0]
    elif event == "socket.connect" and isinstance(args[1], tuple):  # a Unix socket's address is a path
        host = args[1][0]
    else:
        return
    host = host.decode() if isinstance(host, bytes) else host
    if host and host != "localhost" and host != "::1" and not host.startswith("127."):
        raise AssertionError(f"this test tried to reach the network ({host}): stand in for the call that does (tests/hermetic.py)")


sys.addaudithook(_no_network)

REAL = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".compose"  # the account's home, whatever HOME says
GUARDED = ("config.json", "auth.json", ".env", "openrouter.key")
KEYS = ("OPENROUTER_API_KEY", "TEXT_MODEL_API_KEY", "OPENCODE_CONFIG_CONTENT", "TYPESAFE_API_KEY")
CALLERS = ("COMPOSE_TEST_SLOT",  # the slot of a `compose timed` running the suite: a lock under the real home, not a test's
           "HERDR_PANE_ID",  # the herdr pane the suite runs in is the session identity of a watch, crew start, or yolo: a test sets its own
           "COMPOSE_ROLE",  # the suite run in a teammate's tab (a toolsmith's) is no engineering manager: a test sets its own
           "COMPOSE_NO_COMPACT",  # a shell with compaction switched off would change the doctor's compaction line: a test sets its own
           "HERDR_ENV", "HERDR_SOCKET_PATH", "HERDR_SESSION", "HERDR_WORKSPACE_ID", "HERDR_TAB_ID", "HERDR_BIN_PATH",  # the suite is no pane of the user's herdr: a test that needs one sets its own
           "HC_TERMINAL_ID", "HC_TERMINAL_SOCKET", "HC_SCOPE", "REX_SESSION", "REX_BLOCK", "REX_SERVER", "REX_BIN_DIR", "COMPOSE_HOST")  # nor a terminal of the Herdr app or Rex


INSTALLED = {  # what compose's required tools keep in a home, faked so `compose init` goes ahead without the user's machine
    ".local/share/gh/extensions/gh-stack/gh-stack": "#!/bin/sh\necho 'gh stack (fake)'\n",
    ".claude/skills/herdr/SKILL.md": "# herdr (fake)\n",
}


_made = []  # every directory tempfile.mkdtemp made in this process, removed when the test that made it ends (else at exit)
_mkdtemp = tempfile.mkdtemp


def mkdtemp(*a, **kw):
    d = _mkdtemp(*a, **kw)
    _made.append(d)
    return d


def remove_made(since=0):
    """Remove every directory made since `since`, and whatever sits beside one under its name: a pi turn keeps its sessions
    as <clone>.pi-sessions and a crew test adds a <repo>-slot worktree, made by mkdir rather than mkdtemp, so only the
    directory they are named after is tracked. A mkdtemp name is random, so a sibling that starts with it was derived from it."""
    while len(_made) > since:
        parent, name = os.path.split(_made.pop())
        try:
            kin = [e for e in os.listdir(parent) if e.startswith(name)]
        except OSError:
            kin = [name]
        for e in kin:
            shutil.rmtree(os.path.join(parent, e), ignore_errors=True)


_stubs = None  # one read-only file per distinct executable body a test made; every stub path is a symlink to its body's file
_chmod = os.chmod


def stub_store():
    global _stubs
    if _stubs is None:
        _stubs = Path(_mkdtemp(prefix="compose-stubs-")).resolve()
        atexit.register(shutil.rmtree, _stubs, ignore_errors=True)
    return _stubs


def chmod(path, mode, *, dir_fd=None, follow_symlinks=True):
    """os.chmod, with every executable file a test makes shared by body. macOS malware-scans each new executable file on its
    first run (about 150 ms of XprotectService, synchronous), and the suite makes thousands of stub tools with a few dozen
    distinct bodies, so a file given an executable mode is moved into the store under its body's hash (or dropped for the
    twin already there) and its path becomes a symlink, which runs without a new scan. A linked stub given a non-executable
    mode becomes its own file again, and so does one written again through Path.write_text or write_bytes (still executable,
    so it is shared again under its new body). Store files are read-only, so any other way of writing through a link fails
    with PermissionError rather than changing every twin."""
    p = Path(path) if dir_fd is None and follow_symlinks and isinstance(path, (str, os.PathLike)) else None
    if p is not None and p.is_symlink() and str(p.resolve()).startswith(str(stub_store()) + "/"):
        if mode & 0o111:
            return
        body = p.read_bytes()
        p.unlink()
        p.write_bytes(body)
    elif p is not None and mode & 0o111 and p.is_file():
        shared = stub_store() / hashlib.sha256(p.read_bytes()).hexdigest()
        if shared.exists():
            p.unlink()
        else:
            try:
                os.replace(p, shared)
            except OSError:  # another file system: a copy, scanned once for everyone
                shutil.copy2(p, shared)
                p.unlink()
            _chmod(shared, 0o555)
        p.symlink_to(shared)
        return
    return _chmod(path, mode, dir_fd=dir_fd, follow_symlinks=follow_symlinks)


def path_chmod(self, mode, *, follow_symlinks=True):
    """Path.chmod through chmod: on 3.9 it calls the os.chmod pathlib bound at import, which never sees the patch."""
    chmod(self, mode, follow_symlinks=follow_symlinks)


def shared(p):
    return _stubs is not None and p.is_symlink() and str(p.resolve()).startswith(str(_stubs) + "/")


def writing_anew(write):
    """Path.write_text or write_bytes: a linked stub written again is its own file again, with the executable mode it had."""
    def wrapped(self, *a, **kw):
        was_shared = shared(self)
        if was_shared:
            self.unlink()
        out = write(self, *a, **kw)
        if was_shared:
            chmod(self, 0o755)
        return out
    return wrapped


if tempfile.mkdtemp is not mkdtemp:
    tempfile.mkdtemp = mkdtemp
    os.chmod = chmod
    Path.chmod = path_chmod
    Path.write_text = writing_anew(Path.write_text)
    Path.write_bytes = writing_anew(Path.write_bytes)
    atexit.register(remove_made)


def temp_home():
    """{HOME, COMPOSE_CONFIG, DO_NOT_TRACK} for a new temp home that holds only INSTALLED and a fresh trail update cache: no keys,
    no config, no links. trail (graft) spawns a detached child to ask npm for a newer version when ~/.graft/update-check.json
    is a day old or missing, and another to flush telemetry; each writes under HOME after the test removed it, so the home
    came back as an empty .graft. A cache checked now and DO_NOT_TRACK spawn neither. COMPOSE_NO_PREFLIGHT=1 keeps the preflight's
    key calls, gh login check and machine warnings (fc_init.start_checks) out of a test: they ask the network and read this machine.
    COMPOSE_NO_AWAKE=1 keeps a test that reaches run, verify, watch or crew start from leaving a caffeinate on the suite's pid.
    COMPOSE_NO_LOAD=1 switches the load gate off: a test that reaches crew start, timed, run or verify would otherwise read this
    machine's real load and hold or wait when it is high; a test of the gate pops it or patches fc_load.off.
    COMPOSE_NO_PACE=1 switches the fleet pace of Linear and Figma calls (fc_pace) off: a test of a call would otherwise sleep
    its turn; a test of the pace pops it."""
    home = Path(tempfile.mkdtemp(prefix="compose-home-")).resolve()
    (home / "guard").mkdir()
    for rel, text in INSTALLED.items():
        f = home / rel
        f.parent.mkdir(parents=True)
        f.write_text(text)
        f.chmod(0o755)
    (home / ".graft").mkdir()
    (home / ".graft" / "update-check.json").write_text(json.dumps({"latest": None, "checkedAt": int(time.time() * 1000)}))
    return {"HOME": str(home), "COMPOSE_CONFIG": str(home / ".compose" / "config.json"), "DO_NOT_TRACK": "1", "COMPOSE_NO_PREFLIGHT": "1", "COMPOSE_NO_AWAKE": "1", "COMPOSE_NO_LOAD": "1", "COMPOSE_NO_PACE": "1",
            "PATH": guarded_path(), "COMPOSE_TEST_GUARD": str(home / "guard")}


FAKE_LSOF = """#!{python}
import os, sys
data = os.environ.get("COMPOSE_TEST_GUARD")
args = sys.argv[1:]
if data:
    with open(os.path.join(data, "calls"), "a") as f:
        f.write("lsof " + " ".join(args) + "\\n")
if "-p" not in args:  # listeners on the named ports: `-t`. The cwd of named pids (`-p ... -Fpn`) is never known here
    ports = [a.rsplit(":", 1)[1] for a in args if a.startswith("-iTCP:") or a.startswith("tcp:")]
    found = []
    if ports:  # a port the test owns (a server its code under test started): the socket table, never the processes
        import subprocess
        for l in subprocess.run(["netstat", "-anv", "-p", "tcp"], capture_output=True, text=True).stdout.splitlines():
            f = l.split()
            if len(f) > 5 and f[5] == "LISTEN" and f[3].rsplit(".", 1)[-1] in ports:
                found += [x.rsplit(":", 1)[1] for x in f if ":" in x and x.rsplit(":", 1)[1].isdigit()][:1]
    for pid in dict.fromkeys(found):
        print(pid)
"""
FAKE_HERDR = """#!/bin/sh
case "$*" in
  "--version") echo "herdr 99.0.0"; exit 0;;
  "integration status") for a in pi omp claude codex copilot; do echo "$a: current (v1) (/fake/$a)"; done; exit 0;;
esac
echo "herdr $*" >> "${COMPOSE_TEST_GUARD:-/dev/null}/calls"
echo '{"error": {"code": "test_guard", "message": "a test must not reach the real herdr"}}'
exit 1
"""
FAKE_HOST = """#!/bin/sh
echo "{name} $*" >> "${{COMPOSE_TEST_GUARD:-/dev/null}}/calls"
echo '{{"error": {{"kind": "test_guard", "message": "a test must not reach the real {name}"}}}}' >&2
exit 1
"""
FAKE_GIT = """#!/bin/sh
[ "$*" = "--version" ] && { echo "git version 99.0.0"; exit 0; }
echo "git $*" >> "${COMPOSE_TEST_GUARD:-/dev/null}/calls"
echo "fatal: a test must not run git; mock the function that asks it" >&2
exit 128
"""
_guard = None


def guard_dir():
    """The directory holding the fake lsof, herdr, hc, herdr-app, rex, tailscale and git, first on every test's PATH."""
    global _guard
    if _guard is None:
        _guard = Path(_mkdtemp(prefix="compose-guard-")).resolve()
        atexit.register(shutil.rmtree, _guard, ignore_errors=True)
        for name, body in (("lsof", FAKE_LSOF.format(python=sys.executable)), ("herdr", FAKE_HERDR), ("git", FAKE_GIT),
                           *((n, FAKE_HOST.format(name=n)) for n in ("hc", "herdr-app", "rex", "tailscale"))):
            (_guard / name).write_text(body)
            _chmod(_guard / name, 0o755)
    return _guard


def guarded_path():
    return os.pathsep.join([str(guard_dir())] + [p for p in os.environ.get("PATH", "").split(os.pathsep) if p != str(guard_dir())])


def live_process(test):
    """A process of the test's own that stays alive until the test ends, for a test that needs the pid of something running. It
    reads its stdin and ends by itself when the test closes that, so nothing has to end it."""
    p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    test.addCleanup(p.wait, 30); test.addCleanup(p.stdin.close)
    return p


def guard_calls(tool=None, clear=False):
    """The lines the fake lsof and herdr logged for this test (`lsof ...`, `herdr ...`), only `tool`'s when given. `clear` forgets them."""
    f = Path(os.environ["COMPOSE_TEST_GUARD"]) / "calls"
    lines = f.read_text().splitlines() if f.exists() else []
    if clear:
        f.unlink(missing_ok=True)
    return [l for l in lines if tool is None or l.split()[0] == tool]


def guarded(data):
    """Fail the test if it ran the fake herdr or git."""
    calls = Path(data) / "calls"
    lines = calls.read_text().splitlines() if calls.exists() else []
    if herdr := [l for l in lines if l.startswith("herdr ")]:
        raise AssertionError(f"this test ran the real herdr, which starts agents and tabs on the user's machine: {'; '.join(herdr)}")
    if git := [l for l in lines if l.startswith("git ")]:
        raise AssertionError(f"this test ran git ({len(git)} calls, first: {git[0]}); compose has no end-to-end tests, so mock the function that asks git")


def snapshot():
    """Each guarded file's (inode, size, mtime), or None when absent: stat only, nothing is opened."""
    out = {}
    for name in GUARDED:
        try:
            s = (REAL / name).stat()
            out[name] = (s.st_ino, s.st_size, s.st_mtime_ns)
        except FileNotFoundError:
            out[name] = None
    return out


def untouched(before):
    changed = [n for n, s in snapshot().items() if s != before[n]]
    if changed:
        raise AssertionError(f"this test changed the real {REAL}: {', '.join(changed)}")


_run = unittest.TestCase.run
_own = unittest.TestCase.__dict__.get("__init_subclass__")  # TestCase's own, when this Python has one
_init_subclass = _own.__func__ if _own else lambda cls, **kw: super(unittest.TestCase, cls).__init_subclass__(**kw)
_world = {}  # test module name -> {name: module} of the fc_* modules in sys.modules when its last test class was defined


def fc_modules():
    return {n: m for n, m in sys.modules.items() if n.startswith("fc_")}


def remember_world(cls, **kw):
    """A test file reloads every fc_* module at import, so with several files in one process the bin modules' own lazy
    `import fc_x` would find the last file's copies while an earlier file patches its own. The classes are defined after
    the file's reload, so the modules then in sys.modules are the file's world; its tests run in it (see run)."""
    _init_subclass(cls, **kw)
    _world[cls.__module__] = fc_modules()


class in_world:
    """sys.modules holds the fc_* modules of the file a test belongs to for the test, and what it held before after."""
    def __init__(self, test):
        self.world = _world.get(type(test).__module__)

    def __enter__(self):
        if self.world is not None:
            self.before = fc_modules()
            for n in self.before.keys() - self.world.keys():
                del sys.modules[n]
            sys.modules.update(self.world)

    def __exit__(self, *exc):
        if self.world is not None:
            self.world.update({n: m for n, m in fc_modules().items() if n not in self.world})  # a module first imported by a test stays the file's
            for n in fc_modules().keys() - self.before.keys():
                del sys.modules[n]
            sys.modules.update(self.before)


def run(self, result=None):
    made = len(_made)
    env = mock.patch.dict(os.environ, temp_home())
    env.start()
    try:
        self.addCleanup(untouched, snapshot())  # the first cleanup added runs last, after the test's own
        self.addCleanup(guarded, os.environ["COMPOSE_TEST_GUARD"])
        with in_world(self):
            return _run(self, result)
    finally:
        env.stop()
        remove_made(made)  # the test's temp home and every directory it or its setUp made


run.hermetic = True
if not getattr(unittest.TestCase.run, "hermetic", False):
    for k in KEYS + CALLERS:
        os.environ.pop(k, None)
    os.environ.update(temp_home())
    unittest.TestCase.run = run
    unittest.TestCase.__init_subclass__ = classmethod(remember_world)
