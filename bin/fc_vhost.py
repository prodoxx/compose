"""The verify host: a second machine that runs verify's checks and e2e stage (`verify_host`, see fc_where), reached over ssh.

This Mac keeps the orchestration (the review, the fix rounds, Linear, the results) and sends the work: the files git knows in the
verify root (tracked or untracked, never ignored) are copied to ~/.compose/verify/<root> on the host, its `install` and `generate`
run there when the lockfiles changed, and each check runs there as `sh -c` under a login shell, with a time limit that ends its whole
process group. The e2e stage runs there as `compose hostrun e2e` (fc_hostrun) and sends its records and screenshots back. One
`caffeinate -dims` on the host holds it awake for as long as this Mac's verify runs.

A host that does not answer is waited for (`waiting on <host>`), never replaced by this Mac. A host that answers but lacks what the work
needs (compose, a shell, tar) stops the verify with what to install. Imports only lower modules."""
import contextlib, hashlib, io, json, os, re, shlex, subprocess, sys, tarfile, time
from pathlib import Path
import fc_core, fc_proc, fc_worktree

REMOTES = {}  # host -> Remote: one holder, one synced tree and one wait for each machine this process uses
WAIT, POLL = 6 * 3600, 30  # seconds a host may stay offline before the command ends, and between two looks (COMPOSE_HOST_WAIT, COMPOSE_HOST_POLL)
INSTALL_LIMIT = 1800  # seconds `install` may run on the host
# A command's time limit on the host, ending its whole process group (macOS has no timeout(1)): a child in a group of its own, TERM then KILL.
LIMIT = ('use POSIX; my $t = shift; my $p = fork; if (!$p) { setsid; exec @ARGV or die "exec: $!" } '
         '$SIG{ALRM} = sub { kill "TERM", -$p; sleep 2; kill "KILL", -$p; print STDERR "TIMEOUT: did not finish within ${t}s\\n"; exit 124 }; '
         'alarm $t; waitpid $p, 0; exit(($? & 127) ? 128 + ($? & 127) : $? >> 8)')


def ssh_argv(host, script):
    """ssh to `host` running `script`: no prompt can ever be answered, a silent connection ends, and a dead one is noticed."""
    return [os.environ.get("COMPOSE_SSH") or os.environ.get("BP_SSH") or "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4", host, script]


def login(script):
    """`script` run by the host's login shell, so its PATH holds what the user's own terminal has (node, npm, compose)."""
    return f'"$SHELL" -lc {shlex.quote(script)}'


def reachable(host, timeout=25):
    """Whether ssh logs in to `host` and runs a command there."""
    try:
        return fc_proc.run_limited(ssh_argv(host, "true"), timeout=timeout).returncode == 0
    except OSError:
        return False


def wait_for(host, say=fc_core.say):
    """Return once `host` answers, saying `waiting on <host>` while it does not. Exits after COMPOSE_HOST_WAIT seconds (6 hours): nothing
    ever runs on this Mac in its place."""
    limit = time.time() + float(os.environ.get("COMPOSE_HOST_WAIT", WAIT))
    waited = False
    while not reachable(host):
        if time.time() >= limit:
            sys.exit(f"waiting on {host}: it still does not answer, and nothing runs on this Mac in its place. Start it, then run the command again.")
        say(f"waiting on {host}")
        waited = True
        time.sleep(float(os.environ.get("COMPOSE_HOST_POLL", POLL)))
    if waited:
        say(f"{host} answers again")


def preflight(host, compose=True):
    """Exit saying what is missing on `host`: tar and a login shell for every run, compose (and with it Python 3) when the e2e stage runs there."""
    need = "command -v tar >/dev/null || { echo 'tar'; exit 1; }" + ("; " + login("command -v compose >/dev/null") + " || { echo 'compose'; exit 1; }" if compose else "")
    p = fc_proc.run_limited(ssh_argv(host, need), timeout=60)
    if p.returncode:
        what = p.stdout.strip() or p.stderr.strip()[-200:]
        sys.exit(f"verify host {host} cannot run the work: {what} is missing there. " + (
            "Install compose on it (docs/new-machine.md) so `compose` is on the PATH of its login shell, with the keys the e2e stage's models need." if what == "compose" else
            f"Fix that on {host}, then run the command again."))


class Remote:
    """One verify host in use: where the verify root is copied to, and the connection that keeps it awake."""
    def __init__(self, host):
        self.host, self.holder, self.roots, self.compose = host, None, {}, False

    def dest(self, repo):
        return f'"$HOME/.compose/verify/{Path(repo).name}-{hashlib.sha256(str(Path(repo).resolve()).encode()).hexdigest()[:8]}"'

    def root(self, repo):
        """The absolute path of the copy of `repo` on the host (made if it is not there yet), for the paths a command names."""
        if repo not in self.roots:
            p = fc_proc.run_limited(ssh_argv(self.host, f'mkdir -p {self.dest(repo)} && cd {self.dest(repo)} && pwd -P'), timeout=60)
            if p.returncode or not p.stdout.strip():
                sys.exit(f"verify host {self.host}: cannot make {self.dest(repo)} there: {p.stderr.strip()[-200:] or f'ssh exited {p.returncode}'}")
            self.roots[repo] = p.stdout.strip().splitlines()[-1]
        return self.roots[repo]

    def hold(self):
        """caffeinate on the host for as long as its `cat` lives, which is as long as this connection does: it ends with this process however it dies."""
        self.holder = subprocess.Popen(ssh_argv(self.host, "command -v caffeinate >/dev/null && exec caffeinate -dims cat || exec cat"), stdin=subprocess.PIPE,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        fc_proc.HOOKS[f"verify host awake {self.host}"] = self.release

    def release(self):
        if self.holder and self.holder.poll() is None:
            with contextlib.suppress(OSError):
                self.holder.stdin.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.holder.wait(5)
        fc_proc.HOOKS.pop(f"verify host awake {self.host}", None)


def at(host, compose=True, say=fc_core.say):
    """The Remote for `host`, started on first use: waited for while it is offline, checked for what the work needs, and kept awake."""
    if host not in REMOTES:
        wait_for(host, say)
        preflight(host, compose)
        REMOTES[host] = Remote(host)
        REMOTES[host].compose = compose
        REMOTES[host].hold()
        say(f"verify host {host}: the checks" + (" and the e2e stage" if compose else "") + " run there, and it is kept awake while they do")
    elif compose and not REMOTES[host].compose:  # started for checks alone, and now the e2e stage needs compose there
        preflight(host, True)
        REMOTES[host].compose = True
    return REMOTES[host]


def end_all():
    """Let every host go: the connections that keep them awake close."""
    for r in REMOTES.values():
        r.release()
    REMOTES.clear()


def moved(value, olds, dest):
    """`value` with every absolute path under one of `olds` moved under `dest`, in every string, inside dicts and lists too: a command or a case
    that names the verify root, or the project worktree (its `.compose/<project>/e2e` drivers), reaches the copy on the host."""
    olds = sorted({str(o) for o in olds if o} - {dest}, key=len, reverse=True)
    if isinstance(value, dict):
        return {k: moved(v, olds, dest) for k, v in value.items()}
    if isinstance(value, list):
        return [moved(v, olds, dest) for v in value]
    if not olds or not isinstance(value, str):
        return value
    return re.sub(r"(?<![\w.~-])(?:" + "|".join(map(re.escape, olds)) + r")(?=/|$|[\s\"'`;:&|()<>,=])", lambda m: dest, value)


def tracked(repo):
    """The files of `repo` that go to the host, relative: what git lists as tracked or untracked and not ignored, that exist now."""
    out = fc_core.sh(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], repo).stdout.split("\0")
    return sorted({n for n in out if n and "\n" not in n and os.path.lexists(os.path.join(repo, n))})


def project_files(proj):
    """[(path, name in the copy)] of the project's own files an e2e case or a check may name: its verify.json and its e2e folder, under
    `.compose/<project>` there. They are git-ignored, so `tracked` never lists them."""
    base = Path(proj)
    return [(f, f".compose/{base.name}/{f.relative_to(base)}") for f in sorted([base / "verify.json", *(base / "e2e").rglob("*")]) if f.is_file()]


def sync(remote, repo, install=None, generate=None, say=fc_core.say, proj=None):
    """Copy the files of `repo` (and the project's, see project_files) into the host's tree (the files it had that are gone here are removed, what git ignores there is left, as its
    dependency folders), then run `install` there when a lockfile differs from the last install's, and `generate` every time. Exits when the
    copy or the install fails: a check run on a half copy proves nothing.
    shortcut: every file goes each time, gzip alone shrinks it; upgrade to sending what changed since the last sync when a repo is big."""
    names = tracked(repo)
    extra = project_files(proj) if proj else []
    locks = hashlib.sha256()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for n in names:
            tar.add(os.path.join(repo, n), arcname=n, recursive=False)
            if os.path.basename(n) in fc_worktree.LOCKFILES:
                locks.update(n.encode() + Path(repo, n).read_bytes())
        for f, arc in extra:
            tar.add(str(f), arcname=arc, recursive=False)
        data = "\n".join([*names, *(a for _, a in extra)]).encode()
        info = tarfile.TarInfo(".compose-files.new")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    d = remote.dest(repo)
    script = (f'set -e; d={d}; mkdir -p "$d"; cd "$d"; tar -xzf -; '
              'if [ -f .compose-files ]; then sort .compose-files > .o; sort .compose-files.new > .n; '
              'comm -23 .o .n | while IFS= read -r f; do rm -f -- "$f"; done; rm -f .o .n; fi; mv .compose-files.new .compose-files')
    p = subprocess.run(ssh_argv(remote.host, script), input=buf.getvalue(), capture_output=True, timeout=1800)
    if p.returncode:
        sys.exit(f"verify host {remote.host}: copying the work there failed: {p.stderr.decode(errors='replace').strip()[-300:] or f'ssh exited {p.returncode}'}")
    stamp = locks.hexdigest()
    prep = f'cd {d}; '
    if install:
        prep += f'[ "$(cat .compose-install 2>/dev/null)" = {stamp} ] || {{ {login(install)} && echo {stamp} > .compose-install; }}'
    else:
        prep += "true"
    if generate:
        prep += f' && {login(generate)}'
    p = fc_proc.run_limited(ssh_argv(remote.host, prep), timeout=INSTALL_LIMIT)
    if p.returncode:
        sys.exit(f"verify host {remote.host}: install or generate failed there (exit {p.returncode}):\n{(p.stdout + p.stderr)[-800:]}")
    say(f"verify host {remote.host}: {len(names) + len(extra)} file(s) copied" + (" and installed" if install else ""))


def run(host, repo, cmd, env, timeout, install=None, generate=None, say=fc_core.say, proj=None):
    """`cmd` as `sh -c` in the copy of `repo` on `host` (copied first), with the extra variables `env`, a limit of `timeout` seconds that ends its
    whole process group, and the verify's own CompletedProcess back: exit 124 past the limit. A host that stops answering meanwhile is waited for,
    and the check runs again, since a connection that died says nothing of the check."""
    r = at(host, compose=False, say=say)
    for _ in range(20):
        sync(r, repo, install, generate, say, proj)
        exports = "".join(f"export {k}={shlex.quote(str(v))}; " for k, v in env.items())
        here = moved(cmd, (repo, Path(proj).parent.parent if proj else None), r.root(repo))
        inner = f"{exports}exec perl -e {shlex.quote(LIMIT)} {int(timeout)} sh -c {shlex.quote(here)}"
        p = fc_proc.run_limited(ssh_argv(host, f"cd {r.dest(repo)} && {login(inner)}"), timeout=timeout + 120)
        if p.returncode != 255 or reachable(host):  # 255 is ssh's own failure; a command may exit with it too, so the host is asked
            return p
        say(f"check  the connection to {host} was lost; run again once it answers")
        wait_for(host, say)
    sys.exit(f"verify host {host}: the connection kept failing")


def stream(argv, text):
    """Run `argv` with `text` on stdin, printing what it prints as it comes, and return its exit code. It ends with a stop of this process."""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    fc_proc.RUNNING.add(p.pid)
    try:
        p.stdin.write(text)
        p.stdin.close()
        for line in p.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
        return p.wait()
    finally:
        fc_proc.RUNNING.discard(p.pid)


def e2e(host, repo, cfg, known, shots, retry, keep, browser, say=fc_core.say, proj=None):
    """The e2e stage of `cfg`'s cases on `host`, as `compose hostrun e2e` in the copy of `repo` there, its own output printed as it comes. Returns
    the records in the cases' order, their screenshots copied into `shots` here. `browser` is the browser host the stage's browser opens on ('' for
    the verify host itself). Exits when the host cannot run it or the run left no result: a stage that did not run proved nothing."""
    r = at(host, compose=True, say=say)
    send = {k: cfg[k] for k in ("e2e", "e2e_setup", "e2e_setup_wait", "e2e_env", "e2e_browser", "e2e_headed", "install", "generate") if k in cfg}
    for _ in range(20):
        sync(r, repo, cfg.get("install"), cfg.get("generate"), say, proj)
        where = r.root(repo)
        send = moved(send, (repo, Path(proj).parent.parent if proj else None), where)
        req = json.dumps({"cfg": send, "known": known, "retry": retry, "keep": keep, "browser": browser, "shots": bool(shots)})
        code = stream(ssh_argv(host, f'cd {r.dest(repo)} && mkdir -p .compose-host && cat > .compose-host/e2e-request.json && '
                                     + login("exec compose hostrun e2e .compose-host/e2e-request.json")), req)
        if code != 255 or reachable(host):
            break
        say(f"e2e    the connection to {host} was lost; the stage runs again once it answers")
        wait_for(host, say)
    out = subprocess.run(ssh_argv(host, f"cat {r.dest(repo)}/.compose-host/e2e-result.json"), capture_output=True, text=True, timeout=120)
    if out.returncode or not out.stdout.strip():
        sys.exit(f"verify host {host}: the e2e stage left no result (compose hostrun e2e exited {code}); see its output above")
    records = json.loads(out.stdout)["records"]
    if shots:
        fetch(host, f"{r.dest(repo)}/.compose-host/e2e", shots)
        for rec in records:  # the host's path of a case's screenshots is this Mac's now
            if rec.get("record_dir"):
                rec["record_dir"] = str(Path(shots) / Path(rec["record_dir"]).name)
    return records


def fetch(host, remote_dir, into):
    """Copy the folder `remote_dir` on `host` into `into` here, as the cases' screenshots; a missing folder is a stage that took none."""
    p = subprocess.run(ssh_argv(host, f'cd {remote_dir} 2>/dev/null && tar -czf - . || true'), capture_output=True, timeout=600)
    if p.returncode or not p.stdout:
        return
    Path(into).mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(p.stdout), mode="r:gz") as tar:
        for m in tar.getmembers():  # only plain files and folders that stay inside `into`
            if (m.isfile() or m.isdir()) and not os.path.isabs(m.name) and ".." not in Path(m.name).parts:
                tar.extract(m, into)
