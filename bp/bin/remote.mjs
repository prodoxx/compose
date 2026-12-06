// The browser host: a second Mac that shows bp's headed browser, reached over ssh. This file reads the setting, runs ssh, keeps the
// shared connection and checks the host. bp.mjs calls it; nothing here runs unless a browser host is set.
import { spawn, spawnSync } from 'node:child_process';
import { readFileSync, writeFileSync, rmSync, statSync, readdirSync } from 'node:fs';
import { hostname } from 'node:os';
import path from 'node:path';

// An error that stops bp because the browser host cannot be used. `exitCode` 3 means "needs an approval", 4 "cannot be used";
// `reason` is the code bp prints as the last line, so compose and agents can tell the cases apart without reading the words.
export class HostError extends Error {
  constructor(message, exitCode, reason) { super(message); this.exitCode = exitCode; this.reason = reason; }
}

// A name ssh reads as a host: not an option (`-oProxyCommand=...`) and not two words. Also checked on the host a session file names.
export const sshCanTake = (name) => typeof name === 'string' && name !== '' && !name.startsWith('-') && !/\s/.test(name);

// BP_HOST wins when it is set at all, so `BP_HOST= bp ...` turns the host off for one command. A name ssh would read as an option
// (`-oProxyCommand=...`) or split in two is refused here, before any ssh runs.
export function hostName() {
  let name = process.env.BP_HOST; let from = 'BP_HOST';
  if (name === undefined) {
    const file = path.join(process.env.COMPOSE_CONFIG ? path.dirname(process.env.COMPOSE_CONFIG) : `${process.env.HOME}/.compose`, 'config.json');
    // Only a missing file or key means "no browser host". A file bp cannot read must not quietly put the browser on this Mac.
    const broken = (why) => new Error(`cannot read the browser host from ${file}: ${why}. Fix that file, or set the browser host again with compose browser <machine>`);
    let text = null;
    try { text = readFileSync(file, 'utf8'); } catch (e) { if (e.code !== 'ENOENT') throw broken(e.message); }
    let v = null;
    if (text !== null) { try { v = JSON.parse(text)?.browser_host ?? null; } catch (e) { throw broken(`it is not valid JSON (${e.message})`); } }
    if (v !== null && typeof v !== 'string') throw broken(`browser_host is ${JSON.stringify(v)}, not a machine name`);
    name = v || '';
    from = `browser_host in ${file}`;
  }
  if (name && !sshCanTake(name)) throw new Error(`the browser host ${JSON.stringify(name)} (${from}) is not a name ssh can take: it starts with "-" or holds a space. Set it to a machine name or user@host with compose browser <machine>`);
  return name;
}

// The working Mac's short name, as it appears in names on the browser host, which two working Macs may share.
const macName = () => hostname().split('.')[0].toLowerCase().replace(/[^a-z0-9-]/g, '-');
export const paths = (port) => {
  const mac = macName();
  return { session: `/tmp/bp-remote-${port}.json`, control: `/tmp/bp-ssh-${port}.sock`, mac, dir: `/tmp/bp-session-${mac}-${port}`, profile: `/tmp/bp-profile-${mac}-${port}` };
};

const sshBin = () => process.env.BP_SSH || 'ssh';
const SSH_MS = () => Number(process.env.BP_SSH_TIMEOUT) || 15000;
const APPROVAL_S = () => (process.env.BP_APPROVAL_WAIT === undefined || process.env.BP_APPROVAL_WAIT === '' ? 1800 : Number(process.env.BP_APPROVAL_WAIT) || 0);
// ssh joins its command words with spaces and the host's login shell reads them, so every word is quoted for a shell.
const shq = (s) => `'${String(s).replace(/'/g, `'\\''`)}'`;
const sharedOpts = (port) => ['-o', `ControlPath=${paths(port).control}`, '-o', 'BatchMode=yes'];

// Runs BP_SSH and collects its output. `timeout` (ms) kills a run that takes longer; it then resolves with code null and `timedOut`.
// An ssh that something else ended resolves with code null and `signal`.
// `input` (a string, a Buffer or a readable stream) goes to ssh's stdin. An ssh that exits before reading it all (a host that does not
// answer) breaks the pipe; that is not an error of its own, since ssh's exit code already says what went wrong.
export function ssh(args, { timeout = 0, input } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(sshBin(), args, { stdio: [input === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'] });
    let stdout = ''; let stderr = ''; let timedOut = false;
    child.stdout.on('data', (d) => { stdout += d; }); child.stderr.on('data', (d) => { stderr += d; });
    const timer = timeout ? setTimeout(() => { timedOut = true; child.kill('SIGKILL'); }, timeout) : null;
    child.on('error', (e) => { clearTimeout(timer); reject(new Error(`could not run ${sshBin()}: ${e.message}`)); });
    child.on('close', (code, signal) => { clearTimeout(timer); resolve({ code: timedOut ? null : code, stdout, stderr, ...(timedOut ? { timedOut } : signal && { signal }) }); });
    if (input !== undefined) {
      child.stdin.on('error', () => {});
      if (typeof input.pipe === 'function') input.pipe(child.stdin); else child.stdin.end(input);
    }
  });
}

const unreachable = (host, why) => new HostError(`browser host ${host} is not reachable (${why})\nask the product owner what to do; do not run headless or on this Mac unless they say so`, 4, 'unreachable');

// Tailscale may not count an approval when no connection is waiting for it, so after bp ends one connection that does nothing else
// waits in the background, with no keepalive limit, for BP_APPROVAL_WAIT seconds. A small detached node process holds the timer,
// since bp itself exits at once to put the link in front of the agent.
const WATCH = 'const c=require("child_process").spawn(process.argv[1],process.argv.slice(3),{stdio:"ignore"});const t=setTimeout(()=>c.kill(),process.argv[2]*1000);c.on("exit",()=>clearTimeout(t));c.on("error",()=>clearTimeout(t))';
const waitForApproval = (host, seconds) => {
  spawn(process.execPath, ['-e', WATCH, sshBin(), String(seconds), '-o', 'ServerAliveInterval=0', '-o', 'BatchMode=yes', host, 'true'], { detached: true, stdio: 'ignore' }).unref();
};

// Opens the shared connection for this port, which later ssh calls ride on. Resolves true when it opened one, false when one was
// already open. Throws HostError 3 `approval` when Tailscale asks for an approval, and 4 `unreachable` when ssh fails or hangs.
export async function openMaster(host, port) {
  const { control } = paths(port);
  if ((await ssh(['-O', 'check', '-o', `ControlPath=${control}`, host], { timeout: SSH_MS() })).code === 0) return false;
  // A socket whose master is dead (killed with SIGKILL) fails the check but stays. ssh would then log in without multiplexing and leave
  // a background connection that -O exit can never end, so it goes first.
  rmSync(control, { force: true });
  const child = spawn(sshBin(), ['-fN', '-o', 'ControlMaster=yes', '-o', `ControlPath=${control}`, '-o', 'ControlPersist=yes', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3', '-o', 'BatchMode=yes', host], { stdio: ['ignore', 'ignore', 'pipe'] });
  // With -f, ssh exits once it is logged in and its background copy keeps stderr open, so the end is the child's `exit`, not `close`.
  const outcome = await new Promise((resolve) => {
    let stderr = '';
    const done = (r) => { clearTimeout(timer); child.stderr.destroy(); resolve({ ...r, stderr: stderr.trim() }); };
    const timer = setTimeout(() => { child.kill('SIGKILL'); done({ timedOut: true }); }, SSH_MS());
    child.stderr.on('data', (d) => {
      stderr += d;
      const link = stderr.match(/To authenticate, visit: (https:\/\/\S+)/);
      if (link) { child.kill('SIGTERM'); done({ link: link[1] }); }
    });
    child.on('error', (e) => done({ code: null, error: e.message }));
    child.on('exit', (code) => done({ code }));
  });
  if (outcome.link) {
    const wait = APPROVAL_S();
    if (wait > 0) waitForApproval(host, wait);
    throw new HostError(`browser host ${host} needs a Tailscale approval before ssh can log in: ${outcome.link}\nask the product owner to open this link, then run the command again${wait > 0 ? ` (a connection waits for the approval for ${Math.round(wait / 60)} min)` : ''}`, 3, 'approval');
  }
  if (outcome.timedOut) throw unreachable(host, `ssh did not log in within ${SSH_MS() / 1000}s${outcome.stderr ? ': ' + outcome.stderr : ''}`);
  if (outcome.error) throw new Error(`could not run ${sshBin()}: ${outcome.error}`);
  if (outcome.code !== 0) throw unreachable(host, outcome.stderr || `ssh exited ${outcome.code}`);
  return true;
}

// Ends the shared connection for this port, if there is one.
export async function closeMaster(host, port) { await ssh(['-O', 'exit', '-o', `ControlPath=${paths(port).control}`, host], { timeout: SSH_MS() }); }

// Runs a POSIX sh script on the host over the shared connection. A command there gets 30 s unless `opts.timeout` says otherwise.
export const remote = (host, port, script, opts = {}) => ssh([...sharedOpts(port), host, `sh -c ${shq(script)}`], { ...opts, timeout: opts.timeout ?? 30000 });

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
    : `check that browser host ${host} is awake, can reach cdn.playwright.dev and has 500 MB free, then run bp host --install again (or run npx playwright install chromium at that Mac)`;
  throw new HostError(`could not install Chromium ${version} on browser host ${host}: ${why}\n${next}`, 4, 'no-chromium');
}

// The session file on the working Mac: which host, connection, SOCKS port, directory, profile and pid this port's browser has.
export const readSession = (port) => { try { return JSON.parse(readFileSync(paths(port).session, 'utf8')); } catch { return null; } };
export const writeSession = (port, s) => writeFileSync(paths(port).session, JSON.stringify(s) + '\n');
export const dropSession = (port) => rmSync(paths(port).session, { force: true });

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

// Ends $pid and everything it started, for the host's shell: its process group when it leads one (one signal reaches them all).
// Otherwise it and its descendants by pid: each is stopped before its children are listed, so none can start another that the list
// would miss, then all get TERM and go on. KILL after 3 s either way. A process that has ended but was not collected by its parent yet
// (state Z) counts as gone. Needs $pid; only ps, awk and kill.
const END = `kin() { kill -s STOP "$1" 2>/dev/null; for c in $(ps -Ao pid=,ppid= | awk -v p="$1" '$2 == p { print $1 }'); do kin "$c"; done; echo "$1"; }
live() { case "$(ps -o stat= -p "$1" 2>/dev/null)" in ''|Z*) return 1 ;; esac; }
some() { for p in $t; do case "$p" in -*) kill -0 -- "$p" 2>/dev/null && return 0 ;; *) live "$p" && return 0 ;; esac; done; return 1; }
end() {
  if [ "$(ps -o pgid= -p "$pid" | tr -d ' ')" = "$pid" ]; then t=-$pid; kill -s TERM -- $t 2>/dev/null
  else t=$(kin "$pid"); kill -s TERM -- $t 2>/dev/null; kill -s CONT -- $t 2>/dev/null; fi
  i=0; while some && [ $i -lt 30 ]; do sleep 0.1; i=$((i+1)); done
  some && kill -s KILL -- $t 2>/dev/null
  i=0; while some && [ $i -lt 20 ]; do sleep 0.1; i=$((i+1)); done
}`;

// Starts `caffeinate -dims <bin> <args>` on the host so it outlives this ssh command (nohup, stdio closed) and leads its own process group
// (set -m), and resolves its pid, which is caffeinate's: it ends when the browser does and keeps the display awake. The started process
// writes <dir>/owner itself, before it becomes caffeinate, so the mark is there even when this ssh command is cut off right after the
// start, and a later stopRemote finds the browser. A process that does not lead its own group (a sh without job control) is ended again
// with its children, and the launch fails: its helpers could not be ended together later.
export async function startRemote(host, port, { bin, args }) {
  const { dir, mac } = paths(port);
  const r = await remote(host, port, `d=${shq(dir)}
${END}
mkdir -p "$d" && rm -f "$d/owner" || exit 1
set -m
nohup sh -c 'printf "{\\"mac\\":\\"%s\\",\\"port\\":%s,\\"pid\\":%s}\\n" "$1" "$2" "$$" > "$3/owner" || exit 1; shift 3; exec caffeinate -dims "$@"' sh ${shq(mac)} ${shq(port)} "$d" ${hostPath(bin)} ${args.map(shq).join(' ')} </dev/null >/dev/null 2>&1 &
pid=$!
i=0; while [ ! -s "$d/owner" ] && live "$pid" && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done
if [ ! -s "$d/owner" ]; then live "$pid" && end; echo "the browser's process did not write its mark $d/owner" >&2; exit 1; fi
if [ "$(ps -o pgid= -p "$pid" | tr -d ' ')" != "$pid" ]; then end; rm -rf "$d"; echo nogroup; exit 0; fi
echo "pid=$pid"`);
  if (r.code === 0 && /^nogroup$/m.test(r.stdout)) throw new Error(`the browser bp started on browser host ${host} did not get a process group of its own, so bp could not have ended it together with its helpers later, and bp ended it again. The sh that ssh runs on that Mac has no job control (set -m does nothing there): make /bin/sh on that Mac bash, as macOS ships it, then run the command again`);
  const pid = Number((r.stdout.match(/^pid=(\d+)$/m) || [])[1]);
  if (r.code !== 0 || !pid) throw unreachable(host, `starting the browser failed: ${r.timedOut ? 'no answer in 30s' : r.stderr.trim() || `ssh exited ${r.code ?? `on ${r.signal}`}`}`);
  return pid;
}

// Stops this session's browser on the host and removes <dir>. Only a process that passes the owner test is signalled, with everything it
// started (see END). Resolves 'stopped', or 'none' when no browser of this session was there.
export async function stopRemote(host, port) {
  const r = await remote(host, port, `d=${shq(paths(port).dir)}; port=${shq(port)}
${OWNED}
${END}
if owned; then end; echo stopped; else echo none; fi
rm -rf "$d"`);
  if (r.code !== 0 || !/^(stopped|none)$/m.test(r.stdout)) throw unreachable(host, `stopping the browser failed: ${r.timedOut ? 'no answer in 30s' : r.stderr.trim() || `ssh exited ${r.code}`}`);
  return r.stdout.match(/^(stopped|none)$/m)[1];
}

// Who holds the debug port on the host: 'free', 'mine' (this Mac's own session for this port, by the owner test) or 'other'. A connection
// curl cannot make (exit 7) means nothing listens; any other outcome means something does.
export async function portOwner(host, port) {
  const r = await remote(host, port, `d=${shq(paths(port).dir)}; port=${shq(port)}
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
export async function reconnect(port) {
  const file = paths(port).session; const now = hostName();
  let s;
  try { s = JSON.parse(readFileSync(file, 'utf8')); } catch (e) { throw lostSession(now || 'the browser host', port, `its session file ${file} cannot be read: ${e.message}`); }
  const host = s?.host;
  if (!sshCanTake(host)) throw lostSession(now || 'the browser host', port, `its session file ${file} names no host ssh can take: ${JSON.stringify(host)}`);
  if (host !== now) throw lostSession(host, port, `the browser host is ${now ? `now ${now}` : 'turned off'}`);
  const socks = Number(s.socks);
  if (!Number.isInteger(socks) || socks <= 0) throw lostSession(host, port, `its session file ${file} holds no SOCKS port`);
  await closeMaster(host, port);
  try {
    await openMaster(host, port);
    await openPaths(host, port, socks);
  } catch (e) {
    if (e.exitCode === 3) throw e;
    await closeMaster(host, port);
    throw lostSession(host, port, `the connection could not be opened again: ${e.message.split('\n')[0]}`);
  }
}

const sizeOf = (p) => { const st = statSync(p); return st.isDirectory() ? readdirSync(p).reduce((n, f) => n + sizeOf(path.join(p, f)), 0) : st.size; };

// Copies a file or a directory from this Mac into <dir>/<sub>/ on the host, in place of an earlier copy of the same name, and resolves its
// path there. A tar of it streams through the shared connection into `tar -x`, so no name needs quoting and the host needs no rsync or scp.
// Links are followed, so a link copies what it points to. The copy may take 60 s plus 4 ms per KB (it must move at 256 KB/s or more),
// so a large file over a slow tailnet path is not cut off and a stuck one still ends.
export async function copyTo(host, port, localPath, sub) {
  const src = path.resolve(localPath); const name = path.basename(src);
  let bytes;
  try { bytes = sizeOf(src); } catch (e) { throw new Error(`cannot copy ${src} to browser host ${host}: ${e.code === 'ENOENT' ? 'there is no file or directory there' : e.message}. Check the path, then run the command again`); }
  const into = `${paths(port).dir}/${sub}`; const limit = 60000 + Math.ceil(bytes / 256);
  const tar = spawn('tar', ['-c', '-f', '-', '-L', '--no-xattrs', '--no-mac-metadata', '-C', path.dirname(src), `./${name}`], { stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, COPYFILE_DISABLE: '1' } });
  let tarErr = ''; tar.stderr.on('data', (d) => { tarErr += d; });
  const tarDone = new Promise((resolve) => { tar.on('exit', (code) => resolve(code)); tar.on('error', (e) => { tarErr += e.message; resolve(null); }); });
  const r = await remote(host, port, `t=${shq(into)}
mkdir -p "$t" && rm -rf "$t"/${shq(name)} && tar -x -f - -C "$t"`, { input: tar.stdout, timeout: limit });
  if (r.code !== 0) {
    // A tar that ssh stopped reading from would wait on a full pipe for ever.
    tar.kill(); await tarDone;
    throw new HostError(`could not copy ${src} to browser host ${host} (${r.timedOut ? `the copy took over ${Math.round(limit / 1000)}s` : r.stderr.trim() || `ssh exited ${r.code}`})\nask the product owner what to do; do not run headless or on this Mac unless they say so`, 4, 'unreachable');
  }
  const tarCode = await tarDone;
  if (tarCode !== 0) throw new Error(`could not read ${src} to copy it to browser host ${host}: ${tarErr.trim() || `tar exited ${tarCode}`}`);
  return `${into}/${name}`;
}
