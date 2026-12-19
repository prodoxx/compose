// The browser host: a second Mac that shows bp's headed browser, reached over ssh. This file reads the setting, runs ssh, keeps the
// shared connection and checks the host. bp.mjs calls it; nothing here runs unless a browser host is set.
import { spawn, spawnSync } from 'node:child_process';
import { readFileSync, writeFileSync, rmSync, statSync, readdirSync, existsSync, openSync, closeSync } from 'node:fs';
import { hostname, userInfo } from 'node:os';
import { createHash } from 'node:crypto';
import path from 'node:path';

// An error that stops bp because the browser host cannot be used. `exitCode` 3 means "needs an approval", 4 "cannot be used";
// `reason` is the code bp prints as the last line, so compose and agents can tell the cases apart without reading the words.
export class HostError extends Error {
  constructor(message, exitCode, reason) { super(message); this.exitCode = exitCode; this.reason = reason; }
}

// A name ssh reads as a host: not an option (`-oProxyCommand=...`) and not two words. Also checked on the host a session file names.
export const sshCanTake = (name) => typeof name === 'string' && name !== '' && !name.startsWith('-') && !/\s/.test(name);

// The config.json bp reads (COMPOSE_CONFIG's directory, else ~/.compose), as the settings in force: the top level with the active
// workspace's entry over it, key by key. Only a missing file means "no settings". A file bp cannot read must not quietly put the browser on
// this Mac, so it stops bp with the file named.
function configSettings() {
  const file = path.join(process.env.COMPOSE_CONFIG ? path.dirname(process.env.COMPOSE_CONFIG) : `${process.env.HOME}/.compose`, 'config.json');
  const broken = (why) => new Error(`cannot read the browser host from ${file}: ${why}. Fix that file, or set the browser host again with compose browser <machine>`);
  let text = null;
  try { text = readFileSync(file, 'utf8'); } catch (e) { if (e.code !== 'ENOENT') throw broken(e.message); }
  if (text === null) return { file, settings: {} };
  let doc;
  try { doc = JSON.parse(text); } catch (e) { throw broken(`it is not valid JSON (${e.message})`); }
  // A file that parses to a number, a string, a list or null holds no settings at all; that is a broken file, not "no browser host".
  if (doc === null || typeof doc !== 'object' || Array.isArray(doc)) throw broken(`it holds ${doc === null ? 'null' : Array.isArray(doc) ? 'a list' : `a ${typeof doc}`}, not a JSON object`);
  const ws = doc.workspace && doc.workspace !== 'default' ? doc.workspaces?.[doc.workspace] : null;
  return { file, settings: { ...doc, ...(ws && typeof ws === 'object' ? ws : {}) } };
}

// BP_HOST wins when it is set at all, so `BP_HOST= bp ...` turns the host off for one command; then the active workspace's browser_host
// over the top level's. compose sets BP_HOST for a project's teammates, so a project's own browser_host reaches bp this way. A name ssh
// would read as an option (`-oProxyCommand=...`) or split in two is refused here, before any ssh runs.
export function hostName() {
  let name = process.env.BP_HOST; let from = 'BP_HOST';
  if (name === undefined) {
    const { file, settings } = configSettings();
    const v = settings.browser_host ?? null;
    if (v !== null && typeof v !== 'string') throw new Error(`cannot read the browser host from ${file}: browser_host is ${JSON.stringify(v)}, not a machine name. Fix that file, or set the browser host again with compose browser <machine>`);
    name = v || '';
    from = `browser_host in ${file}`;
  }
  if (name && !sshCanTake(name)) throw new Error(`the browser host ${JSON.stringify(name)} (${from}) is not a name ssh can take: it starts with "-" or holds a space. Set it to a machine name or user@host with compose browser <machine>`);
  return name;
}

// `local_runs`: `deny` means nothing of a verify or a hand test runs on this Mac, so bp opens no browser here, headless or not.
// BP_LOCAL_RUNS wins (compose sets it for a project's teammates), then the workspace's local_runs over the top level's, else allow.
export function localRuns() {
  let v = process.env.BP_LOCAL_RUNS; let from = 'BP_LOCAL_RUNS';
  if (v === undefined) { const c = configSettings(); v = c.settings.local_runs ?? 'allow'; from = `local_runs in ${c.file}`; }
  if (v !== 'allow' && v !== 'deny') throw new Error(`${from} is ${JSON.stringify(v)}, which is neither allow nor deny`);
  return v;
}

// With local_runs deny and the browser host not answering, a launch waits for it instead of falling back to this Mac: it retries every
// BP_HOST_POLL ms (default 15000) for BP_HOST_WAIT s (default 300) and says `waiting on <host>`, then ends with exit 4, reason `waiting`.
// Only a host that does not answer is waited for; an approval, a taken port or a host with no Chromium need a person.
export async function waitingOn(host, work) {
  const limit = Date.now() + (process.env.BP_HOST_WAIT === undefined ? 300 : Number(process.env.BP_HOST_WAIT)) * 1000;
  const poll = Number(process.env.BP_HOST_POLL) || 15000;
  for (;;) {
    try { return await work(); } catch (e) {
      if (!(e instanceof HostError) || e.reason !== 'unreachable' || stopping()) throw e;
      if (Date.now() >= limit) throw new HostError(`waiting on ${host}: it still does not answer (${e.message.split('\n')[0]})\nlocal_runs is deny, so nothing runs on this Mac: run the command again to keep waiting, or ask the product owner`, 4, 'waiting');
      console.error(`bp: waiting on ${host}`);
      await new Promise((r) => setTimeout(r, poll));
    }
  }
}

// Where bp keeps what it names by port: on this Mac the session file, the control socket and the default profile of a browser here; on
// the browser host the session directory and the default profile there. It is /tmp. BP_TMP names another directory for bp's own tests,
// which give every test one of its own (on both "Macs", since the fake host is this machine); it is not in bp help.
const root = () => process.env.BP_TMP || '/tmp';
const clean = (s) => String(s).toLowerCase().replace(/[^a-z0-9-]/g, '-');

// The id of the working Mac in names on the browser host, which several working Macs may share: the login name of the user, for a
// person who reads those names, and the first 8 hex digits of the SHA-256 of the hardware UUID (IOPlatformUUID), which is what tells
// two Macs apart. Neither follows the network. The Mac's own names are left out on purpose: the kernel host name follows DHCP and
// reverse DNS, and LocalHostName and ComputerName are both renamed ("-2", " (2)") when Bonjour sees a name conflict, and an id that
// changes between launch and kill leaves a browser on the host that kill cannot find. With no UUID to read (ioreg missing or failing),
// it is the short host name alone, as it was before.
export const macIdOf = ({ user, uuid, host }) => (uuid
  ? `${clean(user || 'mac')}-${createHash('sha256').update(String(uuid).toUpperCase()).digest('hex').slice(0, 8)}`
  : clean(String(host).split('.')[0]) || 'mac');
let id = null;
// BP_MAC_ID sets the id as it is (bp's tests use it, so none needs ioreg). Read once per run, and only by a command that needs it.
const macId = () => {
  if (id) return id;
  if (process.env.BP_MAC_ID) return (id = clean(process.env.BP_MAC_ID));
  const r = spawnSync('ioreg', ['-rd1', '-c', 'IOPlatformExpertDevice'], { encoding: 'utf8', timeout: 5000 });
  const uuid = r.status === 0 ? (r.stdout.match(/"IOPlatformUUID" = "([0-9A-Fa-f-]+)"/) || [])[1] : '';
  let user = ''; try { user = userInfo().username; } catch {}
  return (id = macIdOf({ user, uuid, host: hostname() }));
};
// `mac`, `dir` and `profile` are read lazily, so a command that only needs this Mac's files never runs ioreg.
export const paths = (port) => ({
  session: `${root()}/bp-remote-${port}.json`, control: `${root()}/bp-ssh-${port}.sock`, local: `${root()}/bp-profile-${port}`,
  get mac() { return macId(); }, get dir() { return `${root()}/bp-session-${macId()}-${port}`; }, get profile() { return `${root()}/bp-profile-${macId()}-${port}`; },
});
// Is `dir` exactly a session directory of this port, <root>/bp-session-<id>-<port>? A directory from a session file goes into commands on
// the host (rm -rf among them), so nothing else is ever taken from one.
const sessionDir = (dir, port) => typeof dir === 'string' && dir.startsWith(`${root()}/bp-session-`) && dir.endsWith(`-${port}`) && /^[a-z0-9-]+$/.test(dir.slice(`${root()}/bp-session-`.length, -`-${port}`.length));

const sshBin = () => process.env.BP_SSH || 'ssh';
const SSH_MS = () => Number(process.env.BP_SSH_TIMEOUT) || 15000;
const APPROVAL_S = () => (process.env.BP_APPROVAL_WAIT === undefined || process.env.BP_APPROVAL_WAIT === '' ? 1800 : Number(process.env.BP_APPROVAL_WAIT) || 0);
// ssh joins its command words with spaces and the host's login shell reads them, so every word is quoted for a shell.
const shq = (s) => `'${String(s).replace(/'/g, `'\\''`)}'`;
// An ssh that logs in gives up on a host that does not answer after BP_SSH_TIMEOUT, also when bp is no longer there to end it.
const connectOpt = () => ['-o', `ConnectTimeout=${Math.max(1, Math.ceil(SSH_MS() / 1000))}`];
// A call that rides the shared connection. ControlMaster=no is said out loud, so a `ControlMaster auto` in the user's own ssh config
// cannot make such a call open a connection of that kind in place of one that died.
const sharedOpts = (port) => ['-o', 'ControlMaster=no', '-o', `ControlPath=${paths(port).control}`, '-o', 'BatchMode=yes', ...connectOpt()];
const cannotRun = (why) => new Error(`could not run ${sshBin()}: ${why}. Install OpenSSH, or set BP_SSH to the ssh program to use, then run the command again`);

// Tailscale's approval line in what ssh printed. A link counts only once the whitespace after it has arrived, or the output has ended,
// so a link cut at the edge of a chunk is never taken for the whole one.
const approvalLink = (text, ended) => (text.match(ended ? /To authenticate, visit: (https:\/\/\S+)(?=\s|$)/ : /To authenticate, visit: (https:\/\/\S+)(?=\s)/) || [])[1] || null;

// What this command has open, so it can be closed when bp is stopped (SIGINT, SIGTERM) or gives up (a deadline): the ssh processes in
// flight, the shared connections it opened and has not closed or handed to a session (control path -> host), and what a command wants
// done before those are closed (a launch stops the browser it started).
const running = new Set(); const opened = new Map(); const hooks = [];
let halted = null;
// Registers `fn` to run when bp gives up, before the connections are closed. Returns a function that takes it back.
export const beforeClose = (fn) => { hooks.push(fn); return () => { const i = hooks.indexOf(fn); if (i >= 0) hooks.splice(i, 1); }; };
// The connection of this port now belongs to a session: bp no longer closes it when it stops.
export const keepMaster = (port) => { opened.delete(paths(port).control); };
// Ends every ssh in flight, runs the hooks, then closes the connections this command opened. After it has started, only calls marked
// `last` (the cleanup's own) still run ssh; any other call waits for ever, since the process is about to exit. Resolves when all is closed.
export function giveUp() {
  halted ??= (async () => {
    for (const c of running) c.kill('SIGKILL');
    for (const fn of hooks.splice(0)) await fn().catch(() => {});
    for (const [control, host] of [...opened]) { await ssh(['-O', 'exit', '-o', `ControlPath=${control}`, host], { timeout: SSH_MS(), last: true }).catch(() => {}); opened.delete(control); }
  })();
  return halted;
}
let armed = false; let signalled = false;
// True once a signal is ending bp: its handler closes what bp opened and exits, so nothing else should report or exit meanwhile.
export const stopping = () => signalled;
// From the first ssh on, a signal that would end bp closes what bp opened first. A second signal ends bp at once.
const arm = () => {
  if (armed) return; armed = true;
  for (const [signal, n] of [['SIGINT', 2], ['SIGTERM', 15]]) {
    process.on(signal, () => {
      if (signalled) process.exit(128 + n);
      signalled = true;
      giveUp().finally(() => { console.error(`bp: stopped by ${signal}; what this command opened on the browser host is closed`); process.exit(128 + n); });
    });
  }
};

// Runs BP_SSH and collects its output. `timeout` (ms) kills a run that takes longer; it then resolves with code null and `timedOut`.
// An ssh that something else ended resolves with code null and `signal`. With `watch`, a Tailscale approval link on stderr ends the run
// and resolves with code null and `link`: such an ssh would wait for the approval for as long as it is allowed to.
// `input` (a string, a Buffer or a readable stream) goes to ssh's stdin. An ssh that exits before reading it all (a host that does not
// answer) breaks the pipe; that is not an error of its own, since ssh's exit code already says what went wrong.
export function ssh(args, { timeout = 0, input, watch = false, last = false } = {}) {
  if (halted && !last) return new Promise(() => {});
  arm();
  return new Promise((resolve, reject) => {
    const child = spawn(sshBin(), args, { stdio: [input === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'] });
    running.add(child);
    let stdout = ''; let stderr = ''; let timedOut = false; let link = null; let grace; let settled = false;
    child.stdout.on('data', (d) => { stdout += d; });
    child.stderr.on('data', (d) => { stderr += d; if (watch && !link && (link = approvalLink(stderr, false))) child.kill('SIGTERM'); });
    const timer = timeout ? setTimeout(() => { timedOut = true; child.kill('SIGKILL'); }, timeout) : null;
    // The end is `close`, when all output has been read. But an ssh that rides a shared connection hands its output pipes to that
    // connection's process, which keeps them open for as long as the command runs on the host: for ever on a connection that carries
    // nothing any more. So once this ssh has exited, a run bp ended itself is over at once, and any other within 5 s.
    const finish = (code, signal) => {
      if (settled) return; settled = true;
      clearTimeout(timer); clearTimeout(grace); running.delete(child); child.stdout.destroy(); child.stderr.destroy();
      if (watch && !timedOut) link ??= code === 0 ? null : approvalLink(stderr, true);
      resolve(link ? { code: null, stdout, stderr, link } : { code: timedOut ? null : code, stdout, stderr, ...(timedOut ? { timedOut } : signal && { signal }) });
    };
    child.on('error', (e) => { if (settled) return; settled = true; clearTimeout(timer); running.delete(child); reject(cannotRun(e.message)); });
    child.on('exit', (code, signal) => { if (timedOut || link || halted) finish(code, signal); else grace = setTimeout(() => finish(code, signal), 5000); });
    child.on('close', (code, signal) => finish(code, signal));
    if (input !== undefined) {
      child.stdin.on('error', () => {});
      if (typeof input.pipe === 'function') input.pipe(child.stdin); else child.stdin.end(input);
    }
  });
}

// ssh's own words for a host whose key this Mac has not accepted yet. BatchMode cannot ask, so the person has to once.
const noKey = (host, why) => (/Host key verification failed/.test(why) ? `ssh does not know its host key yet: run ssh ${host} once in a terminal on this Mac and accept the key, then run the command again` : why);
const unreachable = (host, why) => new HostError(`browser host ${host} is not reachable (${noKey(host, why)})\nask the product owner what to do; do not run headless or on this Mac unless they say so`, 4, 'unreachable');

// Tailscale may not count an approval when no connection is waiting for it, so after bp ends one connection that does nothing else
// waits in the background, with no keepalive limit, for BP_APPROVAL_WAIT seconds. A small detached node process holds the timer,
// since bp itself exits at once to put the link in front of the agent. The connection is of no shared kind, whatever the user's ssh
// config says, so it never takes a shared connection's place.
const WATCH = 'const c=require("child_process").spawn(process.argv[1],process.argv.slice(3),{stdio:"ignore"});const t=setTimeout(()=>c.kill(),process.argv[2]*1000);c.on("exit",()=>clearTimeout(t));c.on("error",()=>clearTimeout(t))';
// One waiter per host: its pid is kept in a small file under bp's temp root, named by the host (readable part plus a hash, so two
// names that clean() makes alike never share one). A run that meets the approval again starts no second waiter while the first is
// alive. Alive means signal 0 reaches the pid AND its command line is a waiter's for this host, so a pid the system gave to another
// process since never counts. Nothing here sends a real signal.
const waiterFile = (host) => `${root()}/bp-approval-${clean(host).slice(0, 40)}-${createHash('sha256').update(host).digest('hex').slice(0, 8)}.pid`;
const waiterAlive = (host) => {
  let pid;
  try { pid = Number(readFileSync(waiterFile(host), 'utf8').trim()); } catch { return false; }
  if (!Number.isInteger(pid) || pid <= 1) return false;
  try { process.kill(pid, 0); } catch (e) { if (e.code !== 'EPERM') return false; }
  const r = spawnSync('ps', ['-ww', '-o', 'command=', '-p', String(pid)], { encoding: 'utf8', timeout: 5000 });
  const cmd = r.status === 0 ? r.stdout.trim() : '';
  return cmd.includes('ControlPath=none') && cmd.includes('ServerAliveInterval=0') && cmd.endsWith(` ${host} true`);
};
const waitForApproval = (host, seconds) => {
  if (waiterAlive(host)) return;
  const child = spawn(process.execPath, ['-e', WATCH, sshBin(), String(seconds), '-o', 'ServerAliveInterval=0', '-o', 'BatchMode=yes', '-o', 'ControlMaster=no', '-o', 'ControlPath=none', ...connectOpt(), host, 'true'], { detached: true, stdio: 'ignore' });
  child.on('error', () => {});
  child.unref();
  if (child.pid) { try { writeFileSync(waiterFile(host), `${child.pid}\n`); } catch {} }
};
// The error for a login Tailscale holds until the product owner approves it, after one connection is left waiting for that.
const approval = (host, link) => {
  const wait = APPROVAL_S();
  if (wait > 0) waitForApproval(host, wait);
  return new HostError(`browser host ${host} needs a Tailscale approval before ssh can log in: ${link}\nask the product owner to open this link, then run the command again${wait > 0 ? ` (a connection waits for the approval for ${Math.round(wait / 60)} min)` : ''}`, 3, 'approval');
};

// How long (s) a connection that no session keeps may sit idle before it ends by itself. bp closes such a connection when it is done;
// this is for a bp that was killed before it could (SIGKILL, a caller's time limit). Measured on OpenSSH against the browser host: an idle
// `-fN` connection with ControlPersist=20 was gone 20 s after it opened, and 20 s after the last command through it.
const IDLE_S = 30;

// One bp command at a time opens or ends this port's shared connection: every bp process on a port shares one control socket, so two
// opening at once left a master that nothing could end, and a reconnect ended the connection a launch was still building. The lock is a
// file holding the pid of its owner; one whose owner is gone is taken over. Re-entrant within a process. BP_LOCK_WAIT (ms) is how long
// to wait for another command (default 120000), then HostError 4.
const held = new Set();
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; } };
export async function withLock(port, fn) {
  if (held.has(port)) return fn();
  const file = `${root()}/bp-lock-${port}`; const wait = Number(process.env.BP_LOCK_WAIT) || 120000; const limit = Date.now() + wait;
  for (;;) {
    try { const fd = openSync(file, 'wx'); writeFileSync(fd, String(process.pid)); closeSync(fd); break; } catch (e) {
      if (e.code !== 'EEXIST') throw e;
      const owner = Number(readFileSync(file, 'utf8')) || 0;
      // A file with no pid yet is its owner mid-write: wait, do not take it over.
      if (owner && !alive(owner)) { rmSync(file, { force: true }); continue; }
      if (Date.now() > limit) throw new HostError(`another bp command (pid ${owner}) has been opening or ending the connection of port ${port} for ${wait / 1000}s\nwait for it, or remove ${file} if that command is gone, then run the command again`, 4, 'unreachable');
      await new Promise((r) => setTimeout(r, 100));
    }
  }
  held.add(port);
  try { return await fn(); } finally { held.delete(port); rmSync(file, { force: true }); }
}

// Opens the shared connection for this port, which later ssh calls ride on. Resolves true when it opened one, false when a working one
// was already open. `keep` is for a session: its connection lives until bp kill closes it. Any other connection ends by itself once it
// is idle (IDLE_S), should bp never close it. Throws HostError 3 `approval` when Tailscale asks for an approval, and 4 `unreachable`
// when ssh fails or hangs.
export const openMaster = (host, port, opts) => withLock(port, () => openMasterLocked(host, port, opts));
async function openMasterLocked(host, port, { keep = false } = {}) {
  const { control } = paths(port);
  const check = await ssh(['-O', 'check', '-o', `ControlPath=${control}`, host], { timeout: SSH_MS() });
  if (check.code === 0) {
    // The check only proves the local ssh is there. After this Mac slept or changed network its connection may carry nothing, so one
    // command is tried through it, and a connection that does not answer is ended and opened again.
    if ((await remote(host, port, 'true', { timeout: SSH_MS() })).code === 0) return false;
    await ssh(['-O', 'exit', '-o', `ControlPath=${control}`, host], { timeout: SSH_MS() });
    rmSync(control, { force: true });
  } else if (check.timedOut) {
    // Something may still be behind a socket that only did not answer in time, and a second connection beside it could never be closed.
    throw new HostError(`the ssh connection of this Mac for port ${port} did not answer within ${SSH_MS() / 1000}s (its control socket is ${control})\nend it with: ssh -O exit -o ControlPath=${control} ${host} (or end that ssh process), then run the command again`, 4, 'unreachable');
  } else if (existsSync(control)) {
    // A socket whose ssh is gone (killed with SIGKILL) refuses the check but stays. ssh would then log in without multiplexing and leave
    // a background connection that -O exit can never end, so the socket goes first: only when nothing answers on it.
    if (!/Connection refused|No such process|No such file or directory/.test(check.stderr)) throw new HostError(`cannot use the ssh control socket ${control}: ${check.stderr.trim() || `ssh -O check exited ${check.code}`}\nremove that file if no ssh uses it, then run the command again`, 4, 'unreachable');
    rmSync(control, { force: true });
  }
  if (halted) return new Promise(() => {});
  arm(); opened.set(control, host);
  const child = spawn(sshBin(), ['-fN', '-o', 'ControlMaster=yes', '-o', `ControlPath=${control}`, '-o', `ControlPersist=${keep ? 'yes' : IDLE_S}`, ...connectOpt(), '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3', '-o', 'BatchMode=yes', host], { stdio: ['ignore', 'ignore', 'pipe'] });
  running.add(child);
  // With -f, ssh exits once it is logged in and its background copy keeps stderr open, so the end is the child's `exit`, not `close`.
  const outcome = await new Promise((resolve) => {
    let stderr = '';
    const done = (r) => { clearTimeout(timer); running.delete(child); child.stderr.destroy(); resolve({ ...r, stderr: stderr.trim() }); };
    const timer = setTimeout(() => { child.kill('SIGKILL'); done({ timedOut: true }); }, SSH_MS());
    child.stderr.on('data', (d) => {
      stderr += d;
      const link = approvalLink(stderr, false);
      if (link) { child.kill('SIGTERM'); done({ link }); }
    });
    child.on('error', (e) => done({ code: null, error: e.message }));
    child.on('exit', (code) => done({ code, link: code === 0 ? null : approvalLink(stderr, true) }));
  });
  if (outcome.code !== 0) opened.delete(control);
  if (outcome.link) throw approval(host, outcome.link);
  if (outcome.timedOut) throw unreachable(host, `ssh did not log in within ${SSH_MS() / 1000}s${outcome.stderr ? ': ' + outcome.stderr : ''}`);
  if (outcome.error) throw cannotRun(outcome.error);
  if (outcome.code !== 0) throw unreachable(host, outcome.stderr || `ssh exited ${outcome.code}`);
  return true;
}

// Ends the shared connection for this port, if there is one. `opts.last` marks a call of the cleanup when bp gives up.
export const closeMaster = (host, port, opts = {}) => (opts.last ? closeMasterLocked(host, port, opts) : withLock(port, () => closeMasterLocked(host, port, opts)));
async function closeMasterLocked(host, port, opts) {
  const { control } = paths(port);
  await ssh(['-O', 'exit', '-o', `ControlPath=${control}`, host], { timeout: SSH_MS(), last: opts.last });
  opened.delete(control);
  if (opts.strays) await endStrays(host, port, { all: true });
}

// Ends the masters of this port's control path that hold no socket: a second master opened beside the first logs in with ControlPersist
// and nothing else could end it. They are found by their command line (`ssh -fN ... ControlMaster=yes ... ControlPath=<this port's>`).
// The one `ssh -O check` reports (Master running (pid=N)) is kept, unless `all`: the connection is being ended anyway. A check that does
// not answer in time ends nothing, since the real master may be behind it. Call it under the port's lock. Returns the pids it ended.
export async function endStrays(host, port, { all = false } = {}) {
  const { control } = paths(port);
  let keep = 0;
  if (!all) {
    const c = await ssh(['-O', 'check', '-o', `ControlPath=${control}`, host], { timeout: SSH_MS() });
    if (c.timedOut) return [];
    keep = Number(/pid=(\d+)/.exec(c.stderr)?.[1]) || 0;
  }
  const ps = spawnSync('ps', ['-Awwo', 'pid=,command='], { encoding: 'utf8', maxBuffer: 1 << 26 });
  const strays = (ps.stdout || '').split('\n').map((l) => /^\s*(\d+)\s+(.*)$/.exec(l)).filter((m) => m && Number(m[1]) !== process.pid && Number(m[1]) !== keep
    && /(^|\s)-fN(\s|$)/.test(m[2]) && m[2].includes('ControlMaster=yes') && m[2].split(/\s+/).includes(`ControlPath=${control}`)).map((m) => Number(m[1]));
  for (const pid of strays) spawnSync('kill', ['-TERM', String(pid)]);
  return strays;
}

// Runs a POSIX sh script on the host over the shared connection. A command there gets 30 s unless `opts.timeout` says otherwise. Should
// the shared connection be gone, ssh logs in on its own for this one command; when Tailscale holds that login for an approval, this
// throws HostError 3 `approval` with the link instead of waiting out the time limit.
export async function remote(host, port, script, opts = {}) {
  const r = await ssh([...sharedOpts(port), host, `sh -c ${shq(script)}`], { ...opts, timeout: opts.timeout ?? 30000, watch: true });
  if (r.link) throw approval(host, r.link);
  return r;
}

// Refuses an absolute profile path the host cannot hold: Chromium makes the missing directories itself, so the nearest one that exists
// has to be writable there. A path of the working Mac's home is the usual case; Chromium only says it "did not open the debug port".
export async function needProfile(host, port, profile) {
  if (!profile.startsWith('/')) return;
  const r = await remote(host, port, `p=${shq(profile)}; while [ ! -e "$p" ]; do p=$(dirname "$p"); done; [ -d "$p" ] && [ -w "$p" ] || echo "refused=$p"`);
  const at = (r.stdout.match(/^refused=(.*)$/m) || [])[1];
  if (at) throw new Error(`--profile (or BP_PROFILE) ${JSON.stringify(profile)} is a path on browser host ${host}, not on this Mac, and it cannot be made there: ${at} is not a directory its user can write to. Give a relative path for a profile that goes with the session, or one under ~/ for a profile that stays on the browser host`);
}

// Runs `work` and gives it `ms` in all. When the time is up, everything this command has open is closed (giveUp) and this throws
// HostError 4 `unreachable` saying the check did not finish; a failure of `work` that the closing itself caused is reported the same way.
export async function within(ms, host, work) {
  let timer; let late = null;
  const over = new Promise((resolve) => { timer = setTimeout(() => { late = giveUp(); resolve(); }, ms); });
  const tooLate = async () => { await late; throw unreachable(host, `the check did not finish within ${ms / 1000} s`); };
  try { return await Promise.race([work(), over.then(tooLate)]); } catch (e) { if (late) await tooLate(); throw e; } finally { clearTimeout(timer); }
}

// One round trip for every fact bp needs. Builds are listed newest first, and only those with a binary for the host's own arch.
const CHECK = `echo "user=$(id -un)"
echo "console=$(stat -f %Su /dev/console 2>/dev/null)"
case "$(uname -m)" in arm64) arch=arm64 ;; *) arch=x64 ;; esac
echo "arch=$arch"
cd "$HOME/Library/Caches/ms-playwright" 2>/dev/null || exit 0
for v in $(ls | grep -E '^chromium-[0-9]+$' | sort -t- -k2 -rn); do
  [ -x "$v/chrome-mac-$arch/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing" ] && echo "chromium=$v"
done
exit 0`;

// The browser host's facts, or a HostError 4 saying what is wrong there and how to fix it.
export async function checkHost(host, port) {
  const r = await remote(host, port, CHECK);
  if (r.code !== 0) throw unreachable(host, r.timedOut ? 'the check did not answer in 30s' : r.stderr.trim() || `ssh exited ${r.code}`);
  const lines = r.stdout.split('\n');
  const one = (k) => (lines.find((l) => l.startsWith(`${k}=`)) || '').slice(k.length + 1);
  const facts = { user: one('user'), console: one('console'), arch: one('arch'), chromium: lines.filter((l) => l.startsWith('chromium=')).map((l) => l.slice(9)) };
  if (facts.user !== facts.console) throw new HostError(`the ssh user ${facts.user} is not the user at the desktop of browser host ${host} (the desktop belongs to ${facts.console || 'nobody'}), so a browser there would have no window: log in at the browser host as ${facts.user}, leave it logged in and awake, then run the command again`, 4, 'no-desktop');
  if (!facts.chromium.length) throw new HostError(`browser host ${host} has no Playwright Chromium for ${facts.arch} in ~/Library/Caches/ms-playwright: run bp host --install to put one there (or npx playwright install chromium at that Mac), then run the command again`, 4, 'no-chromium');
  return { user: facts.user, chromium: facts.chromium, arch: facts.arch };
}

// The newest Playwright Chromium on this Mac whose version can be read: { version, revision } from its Info.plist and its directory
// name, both checked to a strict pattern since they go into a script on the host. Null when there is none.
function localChromium() {
  const dir = `${process.env.HOME}/Library/Caches/ms-playwright`; const arch = process.arch === 'arm64' ? 'arm64' : 'x64';
  let builds = [];
  try { builds = readdirSync(dir).filter((d) => /^chromium-\d+$/.test(d)).sort((a, b) => b.slice(9) - a.slice(9)); } catch {}
  for (const d of builds) {
    const plist = `${dir}/${d}/chrome-mac-${arch}/Google Chrome for Testing.app/Contents/Info.plist`;
    const r = spawnSync('plutil', ['-extract', 'CFBundleShortVersionString', 'raw', '-o', '-', plist], { encoding: 'utf8' });
    const version = r.status === 0 ? r.stdout.trim() : '';
    if (/^\d+(\.\d+){3}$/.test(version)) return { version, revision: d.slice(9) };
  }
  return null;
}

// The download on the host may take INSTALL_CURL_S seconds, and the whole install INSTALL_MS: the zip is about 190 MB, and compose gives
// `bp host --install` 900 s, of which the connection and three checks may take about 105.
const INSTALL_CURL_S = 660;
const INSTALL_MS = 750000;
// Downloads Chrome for Testing <v> for the host's own arch and unpacks it as Playwright lays out chromium-<rev>, in a temporary directory
// beside the builds that the check never counts (it starts with a dot). Only a build whose binary is there is moved into place, a
// chromium-<rev> already there is never touched, and the temporary directory goes on every way out. Needs only sh, curl and ditto.
const INSTALL = (version, revision) => `v=${shq(version)}; rev=${shq(revision)}
case "$(uname -m)" in arm64) arch=arm64 ;; x86_64) arch=x64 ;; *) echo "no Chrome for Testing build exists for this Mac's architecture $(uname -m)" >&2; exit 1 ;; esac
pw="$HOME/Library/Caches/ms-playwright"; dest="$pw/chromium-$rev"
bin="chrome-mac-$arch/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
if [ -e "$dest" ] || [ -L "$dest" ]; then echo "~/Library/Caches/ms-playwright/chromium-$rev is already there with no usable build for $arch in it, and bp never replaces it" >&2; exit 3; fi
mkdir -p "$pw" || exit 1
find "$pw" -maxdepth 1 -name '.bp-install.*' -mmin +60 -exec rm -rf {} + 2>/dev/null
tmp=$(mktemp -d "$pw/.bp-install.XXXXXX") || exit 1
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
url="https://cdn.playwright.dev/builds/cft/$v/mac-$arch/chrome-mac-$arch.zip"
curl -fsSL --connect-timeout 30 --speed-limit 20000 --speed-time 60 --max-time ${INSTALL_CURL_S} -o "$tmp/chrome.zip" "$url" || { c=$?; echo "downloading $url failed (curl exit $c)" >&2; exit 1; }
mkdir "$tmp/build" && ditto -xk "$tmp/chrome.zip" "$tmp/build" || { echo "could not unpack the download from $url with ditto" >&2; exit 1; }
[ -x "$tmp/build/$bin" ] || { echo "the download from $url holds no $bin" >&2; exit 1; }
if [ -e "$dest" ] || [ -L "$dest" ]; then echo "~/Library/Caches/ms-playwright/chromium-$rev appeared while bp was downloading, and bp never replaces it" >&2; exit 3; fi
mv "$tmp/build" "$dest" || exit 1
echo "installed=chromium-$rev"`;

// Puts the working Mac's newest Playwright Chromium version on the host, for the host's arch, and resolves `chromium-<revision>`.
// `say` gets the line printed before the download starts. Throws an Error when this Mac has no Playwright Chromium to read the version
// from, and HostError 4 `no-chromium` with the host's own error text when the download or the unpack fails there.
export async function install(host, port, say = (line) => console.log(line)) {
  const local = localChromium();
  if (!local) throw new Error('this Mac has no Playwright Chromium to take the version from (looked in ~/Library/Caches/ms-playwright): run npx playwright install chromium on this Mac, then run bp host --install again');
  const { version, revision } = local;
  say(`installing Chromium ${version} (chromium-${revision}) on browser host ${host}: a download of about 190 MB, which can take a few minutes`);
  const r = await remote(host, port, INSTALL(version, revision), { timeout: INSTALL_MS });
  if (r.code === 0 && r.stdout.includes(`installed=chromium-${revision}`)) return `chromium-${revision}`;
  const why = r.timedOut ? `it did not finish in ${INSTALL_MS / 1000}s` : r.code === 255 ? `ssh failed: ${r.stderr.trim() || 'exit 255'}` : r.stderr.trim() || `the install exited ${r.code}`;
  const next = r.code === 3 ? 'remove that directory at that Mac, or run npx playwright install chromium there, then run the command again'
    : `check that browser host ${host} is awake, can reach cdn.playwright.dev and has 1 GB free, then run bp host --install again (or run npx playwright install chromium at that Mac)`;
  throw new HostError(`could not install Chromium ${version} on browser host ${host}: ${why}\n${next}`, 4, 'no-chromium');
}

// The session file on the working Mac: which host, connection, SOCKS port, directory, profile and pid this port's browser has. The
// session's commands (kill, upload, reconnect) work in the directory it records, not in one worked out again, so a session survives a
// change of this Mac's id. `loadSession` throws an Error saying why when the file is not valid JSON, names no host ssh can take, or
// records a directory that is not exactly a session directory of this port; `readSession` gives null for all of those.
export function loadSession(port) {
  const file = paths(port).session; let s;
  try { s = JSON.parse(readFileSync(file, 'utf8')); } catch (e) { throw new Error(`its session file ${file} cannot be read: ${e.message}`); }
  if (!sshCanTake(s?.host)) throw new Error(`its session file ${file} names no host ssh can take: ${JSON.stringify(s?.host)}`);
  if (!sessionDir(s.dir, port)) throw new Error(`its session file ${file} names a directory that is not a session directory of this port: ${JSON.stringify(s.dir)}`);
  return s;
}
export const readSession = (port) => { try { return loadSession(port); } catch { return null; } };
export const writeSession = (port, s) => writeFileSync(paths(port).session, JSON.stringify(s) + '\n');
export const dropSession = (port) => rmSync(paths(port).session, { force: true });
// Does a session of any port still record `pane`, the terminal pane its browser was launched from? The pane's mark stays while one does.
export const paneInUse = (pane) => readdirSync(root()).some((f) => { const m = /^bp-remote-(\d+)\.json$/.exec(f); return m && readSession(m[1])?.pane === pane; });

// Opens the two paths of a session on the shared connection: the debug port with the same number on both Macs, and a SOCKS proxy on the
// host that sends the browser's traffic out through this Mac. `socks` asks for that port again (a reconnect); without it ssh picks one.
// Resolves the SOCKS port.
export async function openPaths(host, port, socks) {
  const fwd = (spec) => ssh(['-O', 'forward', '-o', `ControlPath=${paths(port).control}`, ...spec, host], { timeout: SSH_MS() });
  const l = await fwd(['-L', `127.0.0.1:${port}:127.0.0.1:${port}`]);
  if (l.code !== 0) throw new HostError(`could not forward port ${port} of this Mac to browser host ${host} (${l.stderr.trim() || `ssh exited ${l.code}`}): something on this Mac may hold it, pick another BP_PORT`, 4, 'port-taken');
  const r = await fwd(['-R', String(socks || 0)]);
  const got = socks ? Number(socks) : Number(r.stdout.trim());
  if (r.code !== 0 || !got) throw new HostError(`browser host ${host} did not open the SOCKS path${socks ? ` on port ${socks}` : ''} its browser reaches this Mac through (${r.stderr.trim() || `ssh exited ${r.code}`})\nask the product owner what to do; do not run headless or on this Mac unless they say so`, 4, socks ? 'lost' : 'unreachable');
  return got;
}

// The owner test, the one check before anything is done to a process on the host: the pid in <dir>/owner is alive and its command line
// holds this session's debug port. A browser bp did not start never passes it. Sets $pid. Needs $d and $port.
const OWNED = `owned() {
  pid=$(sed -n 's/.*"pid": *\\([0-9][0-9]*\\).*/\\1/p' "$d/owner" 2>/dev/null)
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || return 1
  ps -ww -o command= -p "$pid" | grep -Eq -- "--remote-debugging-port=$port( |\\$)"
}`;
// A path for the host's shell: quoted, with a leading ~/ left to the host's $HOME.
const hostPath = (p) => (p.startsWith('~/') ? `"$HOME"/${shq(p.slice(2))}` : shq(p));
// A browser argument for the host's shell. A profile under ~/ is the one argument that holds a path for the host's $HOME.
const hostArg = (a) => (a.startsWith('--user-data-dir=~/') ? `--user-data-dir=${hostPath(a.slice('--user-data-dir='.length))}` : shq(a));

// Ends $pid and everything it started, for the host's shell: its process group when it leads one (one signal reaches them all).
// Otherwise it and its descendants by pid: each is stopped before its children are listed, so none can start another that the list
// would miss, then all get TERM and go on. KILL after 3 s either way. A process that has ended but was not collected by its parent yet
// (state Z) counts as gone. Needs $pid; only ps, awk and kill. It refuses a $pid that is not a number above 1, whatever its caller checked:
// `kill -- -1` is every process the user owns, and the children of 1 are every app they have open.
const END = `kin() { kill -s STOP "$1" 2>/dev/null; for c in $(ps -Ao pid=,ppid= | awk -v p="$1" '$2 == p { print $1 }'); do kin "$c"; done; echo "$1"; }
live() { case "$(ps -o stat= -p "$1" 2>/dev/null)" in ''|Z*) return 1 ;; esac; }
some() { for p in $t; do case "$p" in -*) kill -0 -- "$p" 2>/dev/null && return 0 ;; *) live "$p" && return 0 ;; esac; done; return 1; }
end() {
  case "$pid" in ''|0|1|*[!0-9]*) return 1 ;; esac
  if [ "$(ps -o pgid= -p "$pid" | tr -d ' ')" = "$pid" ]; then t=-$pid; kill -s TERM -- $t 2>/dev/null
  else t=$(kin "$pid"); kill -s TERM -- $t 2>/dev/null; kill -s CONT -- $t 2>/dev/null; fi
  i=0; while some && [ $i -lt 30 ]; do sleep 0.1; i=$((i+1)); done
  some && kill -s KILL -- $t 2>/dev/null
  i=0; while some && [ $i -lt 20 ]; do sleep 0.1; i=$((i+1)); done
}`;

// Starts `caffeinate -dims <bin> <args>` on the host, in the session directory `dir`, so it outlives this ssh command (nohup, stdio
// closed) and leads its own process group (set -m), and resolves its pid, which is caffeinate's: it ends when the browser does and keeps the display awake. The started process
// writes <dir>/owner itself, before it becomes caffeinate, so the mark is there even when this ssh command is cut off right after the
// start, and a later stopRemote finds the browser. A process that does not lead its own group (a sh without job control) is ended again
// with its children, and the launch fails: its helpers could not be ended together later.
export async function startRemote(host, port, dir, { bin, args }) {
  const { mac } = paths(port);
  const r = await remote(host, port, `d=${shq(dir)}
${END}
mkdir -p "$d" && rm -f "$d/owner" || exit 1
set -m
nohup sh -c 'printf "{\\"mac\\":\\"%s\\",\\"port\\":%s,\\"pid\\":%s}\\n" "$1" "$2" "$$" > "$3/owner" || exit 1; shift 3; exec caffeinate -dims "$@"' sh ${shq(mac)} ${shq(port)} "$d" ${hostPath(bin)} ${args.map(hostArg).join(' ')} </dev/null >"$d/start.log" 2>&1 &
pid=$!
i=0; while [ ! -s "$d/owner" ] && live "$pid" && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done
if [ ! -s "$d/owner" ]; then live "$pid" && end; echo "the browser's process did not write its mark $d/owner" >&2; exit 1; fi
if ! live "$pid"; then echo gone; tail -c 2000 "$d/start.log" 2>/dev/null; exit 0; fi
if [ "$(ps -o pgid= -p "$pid" | tr -d ' ')" != "$pid" ]; then end; rm -rf "$d"; echo nogroup; exit 0; fi
echo "pid=$pid"`);
  // The started process is gone before bp could look at it: the browser did not start (a BP_CHROME that is no browser on that Mac, a
  // build that crashes at once). What it printed is in <dir>/start.log there, and its tail comes back after the line "gone".
  const gone = r.code === 0 && r.stdout.match(/^gone$\n?([\s\S]*)/m);
  if (gone) {
    const said = gone[1].trim();
    throw new Error(`the browser did not start on browser host ${host}: ${bin} ended at once${said ? `, and printed:\n${said}` : ' and printed nothing'}\nCheck that path on that Mac${process.env.BP_CHROME ? ' (it comes from BP_CHROME)' : ''}, then run the command again`);
  }
  if (r.code === 0 && /^nogroup$/m.test(r.stdout)) throw new Error(`the browser bp started on browser host ${host} is alive but did not get a process group of its own, so bp could not have ended it together with its helpers later, and bp ended it again. The sh that ssh runs on that Mac has no job control (set -m does nothing there): make /bin/sh on that Mac bash, as macOS ships it, then run the command again`);
  const pid = Number((r.stdout.match(/^pid=(\d+)$/m) || [])[1]);
  if (r.code !== 0 || !pid) throw unreachable(host, `starting the browser failed: ${r.timedOut ? 'no answer in 30s' : r.stderr.trim() || `ssh exited ${r.code ?? `on ${r.signal}`}`}`);
  return pid;
}

// Stops the browser of the session directory `dir` on the host and removes that directory. Only a process that passes the owner test is signalled, with everything it
// started (see END). Resolves 'stopped', or 'none' when no browser of this session was there. `opts.last` marks a call of the cleanup
// when bp gives up.
export async function stopRemote(host, port, dir, opts = {}) {
  const r = await remote(host, port, `d=${shq(dir)}; port=${shq(port)}
${OWNED}
${END}
if owned; then end; echo stopped; else echo none; fi
rm -rf "$d"`, { last: opts.last });
  if (r.code !== 0 || !/^(stopped|none)$/m.test(r.stdout)) throw unreachable(host, `stopping the browser failed: ${r.timedOut ? 'no answer in 30s' : r.stderr.trim() || `ssh exited ${r.code}`}`);
  return r.stdout.match(/^(stopped|none)$/m)[1];
}

// Who holds the debug port on the host: 'free', 'mine' (the session of the directory `dir`, by the owner test) or 'other'. A connection
// curl cannot make (exit 7) means nothing listens; any other outcome means something does.
export async function portOwner(host, port, dir) {
  const r = await remote(host, port, `d=${shq(dir)}; port=${shq(port)}
${OWNED}
curl -s -o /dev/null -m 3 "http://127.0.0.1:$port/json/version"; c=$?
if owned; then echo mine; elif [ $c -eq 7 ]; then echo free; else echo other; fi`);
  const owner = (r.stdout.match(/^(free|mine|other)$/m) || [])[1];
  if (r.code !== 0 || !owner) throw unreachable(host, `checking port ${port} there failed: ${r.timedOut ? 'no answer in 30s' : r.stderr.trim() || `ssh exited ${r.code}`}`);
  return owner;
}

// A session whose connection could not be brought back. Its browser may still run on the host, but this Mac cannot reach it, and a new
// browser would not have its page state, so the way on is a new session.
export const lostSession = (host, port, why) => new HostError(`the browser session on ${host} was lost (port ${port}: ${why})\nits page state cannot be reached any more: run bp kill, then bp launch to start a new one`, 4, 'lost');

// Brings back a session's lost connection: ends what is left of it, opens it again with its two paths, and asks for the SOCKS port the
// running browser was started with. Throws HostError 4 `lost` when the session file cannot be used or a step fails; an approval request
// stays HostError 3 with its link, since once it is approved the same command brings the session back.
export const reconnect = (port) => withLock(port, () => reconnectLocked(port));
async function reconnectLocked(port) {
  const file = paths(port).session; const now = hostName();
  let s;
  try { s = loadSession(port); } catch (e) { throw lostSession(now || 'the browser host', port, e.message); }
  const host = s.host;
  if (host !== now) throw lostSession(host, port, `the browser host is ${now ? `now ${now}` : 'turned off'}`);
  const socks = Number(s.socks);
  if (!Number.isInteger(socks) || socks <= 0) throw lostSession(host, port, `its session file ${file} holds no SOCKS port`);
  // Whoever held the lock before may have brought the browser back (a launch): then this connection is theirs, and it is left alone.
  if (await fetch(`http://127.0.0.1:${port}/json/version`, { signal: AbortSignal.timeout(5000) }).then(() => true, () => false)) return;
  await closeMaster(host, port);
  try {
    await openMaster(host, port, { keep: true });
    await openPaths(host, port, socks);
    // The connection is the session's again: a signal later in this command must not close it.
    keepMaster(port);
  } catch (e) {
    if (e.exitCode === 3) throw e;
    await closeMaster(host, port);
    throw lostSession(host, port, `the connection could not be opened again: ${e.message.split('\n')[0]}`);
  }
}

const sizeOf = (p) => { const st = statSync(p); return st.isDirectory() ? readdirSync(p).reduce((n, f) => n + sizeOf(path.join(p, f)), 0) : st.size; };

// Copies a file or a directory from this Mac into the directory `into` on the host, in place of an earlier copy of the same name, and
// resolves its path there. A tar of it streams through the shared connection into `tar -x`, so no name needs quoting and the host needs no rsync or scp.
// Links are followed, so a link copies what it points to. The copy may take 60 s plus 4 ms per KB (it must move at 256 KB/s or more),
// so a large file over a slow tailnet path is not cut off and a stuck one still ends.
export async function copyTo(host, port, localPath, into) {
  const src = path.resolve(localPath); const name = path.basename(src);
  // A path with no name of its own (`/`) would tar the whole disk and, on the host, empty `into` itself.
  if (!name || name === '.' || name === '..') throw new Error(`cannot copy ${src} to browser host ${host}: it names no single file or directory`);
  let bytes;
  try { bytes = sizeOf(src); } catch (e) { throw new Error(`cannot copy ${src} to browser host ${host}: ${e.code === 'ENOENT' ? 'there is no file or directory there' : e.message}. Check the path, then run the command again`); }
  const limit = 60000 + Math.ceil(bytes / 256);
  const tar = spawn('tar', ['-c', '-f', '-', '-L', '--no-xattrs', '--no-mac-metadata', '-C', path.dirname(src), `./${name}`], { stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, COPYFILE_DISABLE: '1' } });
  let tarErr = ''; tar.stderr.on('data', (d) => { tarErr += d; });
  const tarDone = new Promise((resolve) => { tar.on('exit', (code) => resolve(code)); tar.on('error', (e) => { tarErr += e.message; resolve(null); }); });
  const r = await remote(host, port, `t=${shq(into)}
mkdir -p "$t" && rm -rf "$t"/${shq(name)} && tar -x -f - -C "$t"`, { input: tar.stdout, timeout: limit });
  if (r.code !== 0) {
    // A tar that ssh stopped reading from would wait on a full pipe for ever.
    tar.kill(); await tarDone;
    // The copy belongs to a session (an upload, or the extension of a launch), so the way on is that session's, not a choice between
    // hosts: try again, and a new session if it keeps failing.
    throw new HostError(`the copy failed: could not copy ${src} to browser host ${host} (${r.timedOut ? `the copy took over ${Math.round(limit / 1000)}s` : r.stderr.trim() || `ssh exited ${r.code}`})\nrun the command again; if it keeps failing, bp kill, then bp launch starts a new session`, 4, 'lost');
  }
  const tarCode = await tarDone;
  if (tarCode !== 0) throw new Error(`could not read ${src} to copy it to browser host ${host}: ${tarErr.trim() || `tar exited ${tarCode}`}`);
  return `${into}/${name}`;
}
