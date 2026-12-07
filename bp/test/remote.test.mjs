import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, chmodSync, existsSync, rmSync, statSync } from 'node:fs';
import { createServer as createTcpServer } from 'node:net';
import { createServer } from 'node:http';
import { tmpdir, hostname, userInfo } from 'node:os';
import path from 'node:path';

const BP = path.resolve(import.meta.dirname, '../bin/bp.mjs');
const FAKE_SSH = path.resolve(import.meta.dirname, '../fixtures/fake-ssh.mjs');
const FAKE_CHROMIUM = path.resolve(import.meta.dirname, '../fixtures/fake-chromium.mjs');
const ARCH = process.arch === 'arm64' ? 'arm64' : 'x64';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

// A working Mac and a browser host, both in one temp directory: HOME is the working Mac's, FAKE_SSH_HOME the host's, and BP_TMP, where bp
// keeps what it names by port on either Mac (/tmp outside the tests), is the directory itself. So no two tests, and no two runs of the
// suite side by side, share a path, and a test removes nothing it did not create. The directory's name is short, since a control socket
// lives in it and a unix socket path may be 104 characters at most. The port is one the OS just gave out, as in bp.test.mjs.
const freePort = () => new Promise((resolve) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(String(port))); }); });
const world = async () => {
  const dir = mkdtempSync('/tmp/bpt-');
  const w = { dir, home: path.join(dir, 'mac'), remoteHome: path.join(dir, 'host'), bin: path.join(dir, 'stubs'), macBin: path.join(dir, 'mac-bin'), log: path.join(dir, 'ssh.log'), port: await freePort(), pids: [] };
  for (const d of [w.home, w.remoteHome, w.bin, w.macBin]) mkdirSync(d);
  // In the fake world the browser host's processes run on this machine. The working Mac's pgrep and pkill, which `bp kill` uses for a
  // browser on this Mac, must not see them, as on two real Macs: a process of the fake host carries --fake-host. Each use is logged.
  const mine = `/usr/bin/pgrep -fl "$2" | grep -v -- '--fake-host'`;
  for (const [name, body] of [['pgrep', `${mine} | grep -q .`], ['pkill', `for p in $(${mine} | cut -d' ' -f1); do kill "$p"; done; exit 0`]]) {
    writeFileSync(path.join(w.macBin, name), `#!/bin/sh\necho "${name} $*" >> "${path.join(dir, 'pkill.log')}"\n${body}\n`); chmodSync(path.join(w.macBin, name), 0o755);
  }
  return w;
};
// The working Mac's id as bp writes it into names on the browser host: the tests set it (BP_MAC_ID), so none needs ioreg.
const MAC = 'test-mac';
const sessionFile = (w) => `${w.dir}/bp-remote-${w.port}.json`;
const sock = (w) => `${w.dir}/bp-ssh-${w.port}.sock`;
const hostDir = (w) => `${w.dir}/bp-session-${MAC}-${w.port}`;
const hostProfile = (w) => `${w.dir}/bp-profile-${MAC}-${w.port}`;
// Every browser a test started (each leads its own process group) is ended, and the world's directory, which holds all bp kept, is removed.
const cleanup = (w) => {
  // Only a process id above 1 is ever signalled: kill(-1) is every process the user owns, kill(0) and kill(-0) this test run's own group,
  // and a session file a test wrote by hand may hold any number.
  for (const pid of w.pids) if (Number.isInteger(pid) && pid > 1) for (const p of [-pid, pid]) try { process.kill(p, 'SIGKILL'); } catch {}
  rmSync(w.dir, { recursive: true, force: true });
};
// bp with the fake ssh; BP_HOST and COMPOSE_CONFIG are cleared so the developer's own setting never reaches a test. Every call of the
// fake ssh is a Node start, which takes seconds on a loaded machine, so ssh gets 10 s here; a test of the time limit sets a short one.
const bpEnv = (w, env) => ({ ...process.env, BP_HOST: undefined, COMPOSE_CONFIG: undefined, BP_HEADLESS: undefined, BP_CHROME: undefined, BP_PROFILE: undefined, BP_EXT: undefined, BP_HOST_TIMEOUT: undefined,
  BP_PORT: w.port, BP_TMP: w.dir, BP_MAC_ID: MAC, BP_SSH: FAKE_SSH, BP_SSH_TIMEOUT: '10000', BP_APPROVAL_WAIT: '0',
  HOME: w.home, PATH: `${w.macBin}:${process.env.PATH}`, FAKE_SSH_HOME: w.remoteHome, FAKE_SSH_LOG: w.log, FAKE_SSH_PATH: w.bin, ...env });
// When this helper's own limit ends bp, the result says so in stderr, which every assertion prints, so it does not read as a wrong status.
const rbp = (args, w, env = {}) => {
  const r = spawnSync(process.execPath, [BP, ...args], { cwd: w.dir, encoding: 'utf8', timeout: 30000, env: bpEnv(w, env) });
  if (r.error || r.signal) r.stderr = `${r.stderr || ''}\n[the test helper ended bp ${args.join(' ')}: signal ${r.signal}, ${r.error?.message || 'no error'}]`;
  return r;
};
// The same, without blocking this process, for a test that serves a page bp's browser loads.
const rbpAsync = (args, w, env = {}) => new Promise((resolve) => {
  const c = spawn(process.execPath, [BP, ...args], { cwd: w.dir, env: bpEnv(w, env) });
  let stdout = ''; let stderr = '';
  c.stdout.on('data', (d) => { stdout += d; }); c.stderr.on('data', (d) => { stderr += d; }); c.on('close', (status) => resolve({ status, stdout, stderr }));
});
// bp started and left running, so a test can signal it: { child, done } where done resolves like rbpAsync.
const rbpStart = (args, w, env = {}) => {
  const child = spawn(process.execPath, [BP, ...args], { cwd: w.dir, env: bpEnv(w, env) });
  let stdout = ''; let stderr = '';
  child.stdout.on('data', (d) => { stdout += d; }); child.stderr.on('data', (d) => { stderr += d; });
  return { child, done: new Promise((resolve) => child.on('close', (status, signal) => resolve({ status, signal, stdout, stderr }))) };
};
const until = async (what, ms = 10000) => { for (const end = Date.now() + ms; Date.now() < end;) { if (await what()) return true; await sleep(50); } return false; };
const sshCalls = (w) => (existsSync(w.log) ? readFileSync(w.log, 'utf8').trim().split('\n').map((l) => JSON.parse(l)) : []);
const lastLine = (s) => s.trim().split('\n').pop();
// A Playwright Chromium on the browser host: the path bp looks for, as a script that runs the fake Chromium with `env` (FAKE_SHOT, FAKE_PRODUCT).
const fakeBuild = (home, rev, env = {}, mark = '') => {
  const macos = path.join(home, `Library/Caches/ms-playwright/chromium-${rev}/chrome-mac-${ARCH}/Google Chrome for Testing.app/Contents/MacOS`);
  mkdirSync(macos, { recursive: true });
  const bin = path.join(macos, 'Google Chrome for Testing');
  const vars = Object.entries(env).map(([k, v]) => `${k}=${v} `).join('');
  writeFileSync(bin, `#!/bin/sh\n${vars}exec "${process.execPath}" "${FAKE_CHROMIUM}" "$@"${mark}\n`); chmodSync(bin, 0o755);
  return bin;
};
// The same on the browser host, where every process carries --fake-host (see world).
const hostBuild = (w, rev, env = {}) => fakeBuild(w.remoteHome, rev, env, ' --fake-host');
const pkills = (w) => (existsSync(path.join(w.dir, 'pkill.log')) ? readFileSync(path.join(w.dir, 'pkill.log'), 'utf8').trim().split('\n') : []);
// A browser on this Mac on the world's port, as a --headless launch leaves one.
const localBrowser = async (w) => {
  const b = spawn(process.execPath, [FAKE_CHROMIUM, `--remote-debugging-port=${w.port}`], { stdio: 'ignore', detached: true }); w.pids.push(b.pid);
  for (let i = 0; i < 100 && !await portAnswers(w.port); i++) await sleep(50);
  return b;
};
const stub = (w, name, script) => { const f = path.join(w.bin, name); writeFileSync(f, `#!/bin/sh\n${script}\n`); chmodSync(f, 0o755); };
// The desktop belongs to the ssh user, whoever sits at this machine's console.
const atDesktop = (w) => stub(w, 'stat', 'id -un');
const me = spawnSync('id', ['-un'], { encoding: 'utf8' }).stdout.trim();
// caffeinate on the browser host: this one drops its flags and becomes the command, so no test keeps this Mac awake.
const ready = (w) => { atDesktop(w); stub(w, 'caffeinate', 'while [ "${1#-}" != "$1" ]; do shift; done\nexec "$@"'); };
const readSession = (w) => JSON.parse(readFileSync(sessionFile(w), 'utf8'));
// A launch's browser is ended by cleanup, also when the test fails before it would stop it.
const launched = (w, r) => { if (existsSync(sessionFile(w))) w.pids.push(readSession(w).pid); const m = r.stdout.match(/ pid (\d+)/); if (m) w.pids.push(Number(m[1])); return r; };
// A process id no process can have (macOS stops below 100000), for a session file whose browser does not exist. Never 1: see cleanup.
const NO_PID = 2147480000;
// A session file as launch writes it, for a browser that is not answering on this port yet.
const writeSessionFile = (w, s = {}) => writeFileSync(sessionFile(w), JSON.stringify({ host: 'air', port: w.port, control: sock(w), socks: 50123, dir: hostDir(w), profile: hostProfile(w), pid: NO_PID, ...s }) + '\n');
const pgid = (pid) => Number(spawnSync('ps', ['-o', 'pgid=', '-p', String(pid)], { encoding: 'utf8' }).stdout.trim());
const portAnswers = (port) => fetch(`http://127.0.0.1:${port}/json/version`).then(() => true, () => false);
const waitGone = async (pid) => { for (let i = 0; i < 40 && alive(pid); i++) await sleep(50); return !alive(pid); };

test('the id of the working Mac is the user name and a hash of the hardware UUID, and does not follow the host name', async () => {
  const { macIdOf } = await import('../bin/remote.mjs');
  const id = macIdOf({ user: 'Reggie.E', uuid: '0A1B2C3D-0000-1111-2222-333344445555', host: 'Reggies-MacBook-Pro.local' });
  assert.match(id, /^reggie-e-[0-9a-f]{8}$/);
  // The host name follows DHCP, reverse DNS and Bonjour renames; the id must not.
  assert.equal(macIdOf({ user: 'Reggie.E', uuid: '0A1B2C3D-0000-1111-2222-333344445555', host: 'dhcp-17.corp.example' }), id);
  assert.equal(macIdOf({ user: 'Reggie.E', uuid: '0a1b2c3d-0000-1111-2222-333344445555', host: 'x' }), id, 'the case of the UUID changed the id');
  // Two Macs of one user, and two users of one Mac, do not share an id.
  assert.notEqual(macIdOf({ user: 'Reggie.E', uuid: 'FFFFFFFF-0000-1111-2222-333344445555', host: 'x' }), id);
  assert.notEqual(macIdOf({ user: 'other', uuid: '0A1B2C3D-0000-1111-2222-333344445555', host: 'x' }), id);
  // With no UUID to read, the short host name alone, as before.
  assert.equal(macIdOf({ user: 'Reggie.E', uuid: '', host: 'Reggies_MacBook-Pro.local' }), 'reggies-macbook-pro');
});

test('bp reads the hardware UUID with ioreg for the id, and falls back to the host name when it cannot', async (t) => {
  const { macIdOf } = await import('../bin/remote.mjs');
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  // ioreg on this Mac, as far as bp reads it.
  writeFileSync(path.join(w.macBin, 'ioreg'), '#!/bin/sh\necho \'    "IOPlatformUUID" = "0A1B2C3D-0000-1111-2222-333344445555"\'\n'); chmodSync(path.join(w.macBin, 'ioreg'), 0o755);
  const id = macIdOf({ user: userInfo().username, uuid: '0A1B2C3D-0000-1111-2222-333344445555', host: hostname() });
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_MAC_ID: undefined, BP_SHOT_TIMEOUT: '5000' }));
  assert.equal(r.status, 0, r.stderr);
  const s = readSession(w);
  assert.equal(s.dir, `${w.dir}/bp-session-${id}-${w.port}`);
  assert.equal(s.profile, `${w.dir}/bp-profile-${id}-${w.port}`);
  assert.equal(JSON.parse(readFileSync(path.join(s.dir, 'owner'), 'utf8')).mac, id);
  const k = rbp(['kill'], w, { BP_HOST: 'air', BP_MAC_ID: undefined });
  assert.equal(k.status, 0, k.stderr);
  writeFileSync(path.join(w.macBin, 'ioreg'), '#!/bin/sh\nexit 1\n');
  const h = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_MAC_ID: undefined, BP_SHOT_TIMEOUT: '5000' }));
  assert.equal(h.status, 0, h.stderr);
  assert.equal(readSession(w).dir, `${w.dir}/bp-session-${macIdOf({ user: 'x', uuid: '', host: hostname() })}-${w.port}`);
});

test('kill and upload use the directory the session file records, also when the id of this Mac has changed since the launch', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const cdp = path.join(w.dir, 'cdp.log');
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', FAKE_LOG: cdp, BP_SHOT_TIMEOUT: '5000' }));
  assert.equal(r.status, 0, r.stderr);
  const { pid } = readSession(w);
  const file = path.join(w.dir, 'cv.pdf'); writeFileSync(file, 'x');
  const u = rbp(['upload', 'about:blank', file], w, { BP_HOST: 'air', BP_MAC_ID: 'renamed' });
  assert.equal(u.status, 0, u.stderr);
  const set = readFileSync(cdp, 'utf8').trim().split('\n').map((l) => JSON.parse(l)).find((m) => m.method === 'DOM.setFileInputFiles');
  assert.equal(set.params.files[0], `${hostDir(w)}/uploads/cv.pdf`);
  const k = rbp(['kill'], w, { BP_HOST: 'air', BP_MAC_ID: 'renamed' });
  assert.equal(k.status, 0, k.stderr);
  assert.equal(k.stdout, `killed Chromium on ${w.port} at browser host air\n`);
  assert.ok(await waitGone(pid), 'the browser of the session is still running on the host');
  assert.ok(!existsSync(hostDir(w)), 'the session directory was left on the host');
});

test('a relative --profile lives in the session directory on the host and goes with it, and ~/ is the host\'s home', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const args = path.join(w.dir, 'args.json');
  const r = launched(w, rbp(['launch', '--profile', 'proof'], w, { BP_HOST: 'air', FAKE_ARGS: args, BP_SHOT_TIMEOUT: '5000' }));
  assert.equal(r.status, 0, r.stderr);
  assert.ok(JSON.parse(readFileSync(args, 'utf8')).includes(`--user-data-dir=${hostDir(w)}/proof`), `the browser did not get the profile in the session directory: ${readFileSync(args, 'utf8')}`);
  assert.match(r.stdout, new RegExp(` profile ${hostDir(w)}/proof browser .* host air\n$`));
  assert.equal(readSession(w).profile, `${hostDir(w)}/proof`);
  // What the browser wrote into its profile goes with the session.
  mkdirSync(`${hostDir(w)}/proof/Default`, { recursive: true }); writeFileSync(`${hostDir(w)}/proof/Default/Cookies`, 'x');
  const k = rbp(['kill'], w, { BP_HOST: 'air' });
  assert.equal(k.status, 0, k.stderr);
  assert.ok(!existsSync(hostDir(w)), 'kill left the session directory, and the profile in it');
  // BP_PROFILE is read the same way, and ~/ is resolved on the host, like BP_CHROME.
  const home = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_PROFILE: '~/my profile', FAKE_ARGS: args, BP_SHOT_TIMEOUT: '5000' }));
  assert.equal(home.status, 0, home.stderr);
  assert.ok(JSON.parse(readFileSync(args, 'utf8')).includes(`--user-data-dir=${w.remoteHome}/my profile`), `~/ was not resolved on the host: ${readFileSync(args, 'utf8')}`);
  assert.equal(rbp(['kill'], w, { BP_HOST: 'air' }).status, 0);
  // A relative path that climbs out, or takes a name bp uses in the session directory, is refused before any ssh runs.
  rmSync(w.log);
  for (const bad of ['../other', 'a/../../b', '..', '.', 'owner', 'ext/p', 'uploads']) {
    const no = rbp(['launch', '--profile', bad], w, { BP_HOST: 'air' });
    assert.equal(no.status, 1, `${bad}: ${no.stdout}${no.stderr}`);
    assert.match(no.stderr, /--profile/, bad);
    assert.ok(!existsSync(w.log), `${bad}: ssh ran`);
  }
});

test('with no browser host, bp host says so and runs no ssh', async () => {
  const w = await world();
  try {
    const r = rbp(['host'], w);
    assert.equal(r.status, 0, r.stderr);
    assert.match(r.stdout, /no browser host/);
    assert.ok(!existsSync(w.log), 'bp ran ssh with no browser host set');
  } finally { cleanup(w); }
});

test('BP_HOST overrides config.json, and an empty BP_HOST means none', async () => {
  const w = await world();
  try {
    mkdirSync(path.join(w.home, '.compose'));
    writeFileSync(path.join(w.home, '.compose/config.json'), JSON.stringify({ browser_host: 'air' }));
    atDesktop(w); hostBuild(w, 9999);
    rbp(['host'], w);
    assert.ok(sshCalls(w).length && sshCalls(w).every((c) => c.argv.includes('air')), 'bp host did not go to the host in config.json');
    rmSync(w.log);
    rbp(['host'], w, { BP_HOST: 'mini' });
    assert.ok(sshCalls(w).length && sshCalls(w).every((c) => c.argv.includes('mini') && !c.argv.includes('air')), 'BP_HOST did not override config.json');
    rmSync(w.log);
    const none = rbp(['host'], w, { BP_HOST: '' });
    assert.equal(none.status, 0, none.stderr);
    assert.match(none.stdout, /no browser host/);
    assert.ok(!existsSync(w.log), 'an empty BP_HOST still ran ssh');
    // COMPOSE_CONFIG names the config file whose directory holds config.json.
    const other = path.join(w.dir, 'cfg'); mkdirSync(other);
    writeFileSync(path.join(other, 'config.json'), JSON.stringify({ browser_host: 'studio' }));
    rbp(['host'], w, { COMPOSE_CONFIG: path.join(other, 'config.json') });
    assert.ok(sshCalls(w).length && sshCalls(w).every((c) => c.argv.includes('studio')), 'COMPOSE_CONFIG was not read');
  } finally { cleanup(w); }
});

test('a config.json bp cannot read stops bp host with the file named, instead of turning the browser host off', async () => {
  const w = await world();
  try {
    mkdirSync(path.join(w.home, '.compose'));
    const file = path.join(w.home, '.compose/config.json');
    for (const [what, body] of [['not valid JSON', '{"browser_host": "air",'], ['a browser_host that is not a string', JSON.stringify({ browser_host: ['air'] })]]) {
      writeFileSync(file, body);
      const r = rbp(['host'], w);
      assert.equal(r.status, 1, `${what}: ${r.stdout}${r.stderr}`);
      assert.ok(r.stderr.includes(file), `${what}: the message does not name ${file}: ${r.stderr}`);
      assert.match(r.stderr, /compose browser <machine>/);
      assert.doesNotMatch(r.stdout, /no browser host/);
      assert.ok(!existsSync(w.log), `${what}: ssh ran`);
      // BP_HOST, even empty, is read before the file, so it still works with a broken config.
      const none = rbp(['host'], w, { BP_HOST: '' });
      assert.equal(none.status, 0, none.stderr);
      assert.match(none.stdout, /no browser host/);
    }
    // A browser_host that is null or empty is not set.
    for (const v of [null, '']) {
      writeFileSync(file, JSON.stringify({ browser_host: v }));
      const r = rbp(['host'], w);
      assert.equal(r.status, 0, r.stderr);
      assert.match(r.stdout, /no browser host/);
    }
  } finally { cleanup(w); }
});

test('a host name that ssh would read as an option is refused before any ssh runs', async () => {
  const w = await world();
  try {
    for (const bad of ['-oProxyCommand=x', 'a b']) {
      const r = rbp(['host'], w, { BP_HOST: bad });
      assert.equal(r.status, 1, bad);
      assert.match(r.stderr, /browser host/);
      assert.ok(!existsSync(w.log), `ssh ran for ${JSON.stringify(bad)}`);
    }
  } finally { cleanup(w); }
});

test('bp host prints the facts of a host that is ready, and closes the connection it opened', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999); hostBuild(w, 1200);
    const r = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(r.status, 0, r.stderr);
    assert.deepEqual(r.stdout.trim().split('\n'), ['host air', `user ${me}`, 'desktop yes', 'chromium chromium-9999 chromium-1200', `port ${w.port} free`, 'ok']);
    const master = sshCalls(w).find((c) => c.argv.includes('-fN'));
    // A connection bp host opens ends by itself when it is idle, so nothing is left for ever should bp be killed before it closes it.
    for (const o of ['ControlMaster=yes', `ControlPath=${sock(w)}`, 'ControlPersist=30', 'ConnectTimeout=10', 'ServerAliveInterval=15', 'ServerAliveCountMax=3', 'BatchMode=yes']) assert.ok(master.argv.includes(o), `the shared connection was opened without ${o}: ${master.argv.join(' ')}`);
    // Every other call rides that connection and never opens one of its own kind, whatever the user's ssh config says.
    const riding = sshCalls(w).filter((c) => !c.argv.includes('-O') && !c.argv.includes('-fN'));
    assert.ok(riding.length >= 2, 'the check and the port check did not both run');
    for (const c of riding) for (const o of ['ControlMaster=no', `ControlPath=${sock(w)}`, 'BatchMode=yes', 'ConnectTimeout=10']) assert.ok(c.argv.includes(o), `a call on the shared connection ran without ${o}: ${c.argv.join(' ')}`);
    assert.ok(!existsSync(sock(w)), 'bp host left the connection it opened');
    // Without BP_PORT there is no port to report on.
    const noPort = rbp(['host'], w, { BP_HOST: 'air', BP_PORT: undefined });
    assert.equal(noPort.status, 0, noPort.stderr);
    assert.doesNotMatch(noPort.stdout, /^port /m);
    assert.equal(lastLine(noPort.stdout), 'ok');
  } finally { cleanup(w); }
});

test('bp host keeps a connection that was already open', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999);
    writeFileSync(sock(w), 'a session of this port');
    const r = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(r.status, 0, r.stderr);
    assert.ok(!sshCalls(w).some((c) => c.argv.includes('-fN') || c.argv.includes('exit')), 'bp host opened or closed a connection a session holds');
    assert.ok(existsSync(sock(w)));
  } finally { cleanup(w); }
});

test('a control socket left by a dead connection is cleared, so bp host opens a real shared connection and closes it', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999);
    // What a master killed with SIGKILL leaves: the socket file with nobody behind it. Real ssh with ControlMaster=yes would then log in
    // as a plain connection, go to the background, and never be ended by -O exit.
    writeFileSync(sock(w), 'dead');
    const r = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(r.status, 0, r.stderr);
    assert.equal(lastLine(r.stdout), 'ok');
    const master = sshCalls(w).find((c) => c.argv.includes('-fN'));
    assert.ok(master, 'no shared connection was opened');
    assert.ok(!existsSync(sock(w)), 'the dead socket is still there, so the connection bp opened could not be closed');
  } finally { cleanup(w); }
});

test('a Tailscale approval request ends bp host with exit 3 and the link', async () => {
  const w = await world();
  try {
    const start = Date.now();
    const r = rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check' });
    assert.ok(Date.now() - start < 10000, `bp host took ${Date.now() - start} ms`);
    assert.equal(r.status, 3, r.stderr);
    assert.match(r.stderr, /https:\/\/login\.tailscale\.com\/a\//);
    assert.match(r.stderr, /ask the product owner to open this link, then run the command again/);
    assert.equal(lastLine(r.stderr), 'reason: approval');
    await sleep(300);
    const calls = sshCalls(w);
    assert.ok(!calls.some((c) => c.argv.includes('ServerAliveInterval=0')), 'BP_APPROVAL_WAIT=0 still left a connection waiting');
    for (const c of calls) assert.ok(!alive(c.pid), `ssh ${c.argv.join(' ')} is still running`);
  } finally { cleanup(w); }
});

test('an approval request leaves one background connection waiting unless BP_APPROVAL_WAIT is 0', async () => {
  const w = await world(); let waiting = [];
  try {
    const r = rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check', BP_APPROVAL_WAIT: '30' });
    assert.equal(r.status, 3, r.stderr);
    for (let i = 0; i < 50 && !waiting.length; i++) { await sleep(100); waiting = sshCalls(w).filter((c) => c.argv.includes('ServerAliveInterval=0')); }
    assert.equal(waiting.length, 1, 'no background connection is waiting for the approval');
    assert.ok(alive(waiting[0].pid), 'the background connection is not running');
    assert.ok(waiting[0].argv.includes('air') && waiting[0].argv.at(-1) === 'true');
    for (const o of ['ControlMaster=no', 'ControlPath=none', 'ConnectTimeout=10']) assert.ok(waiting[0].argv.includes(o), `the waiting connection ran without ${o}, so it could take a shared connection's place or wait for ever to connect: ${waiting[0].argv.join(' ')}`);
    const first = sshCalls(w).find((c) => c.argv.includes('-fN'));
    assert.ok(!alive(first.pid), 'the attempt that met the approval request is still running');
  } finally {
    for (const c of waiting) try { process.kill(c.pid, 'SIGTERM'); } catch {}
    cleanup(w);
  }
});

test('the background approval connection ends by itself after BP_APPROVAL_WAIT seconds', async () => {
  const w = await world(); let waiting = [];
  try {
    rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check', BP_APPROVAL_WAIT: '1' });
    for (let i = 0; i < 50 && !waiting.length; i++) { await sleep(100); waiting = sshCalls(w).filter((c) => c.argv.includes('ServerAliveInterval=0')); }
    assert.equal(waiting.length, 1);
    for (let i = 0; i < 40 && alive(waiting[0].pid); i++) await sleep(100);
    assert.ok(!alive(waiting[0].pid), 'the background connection outlived BP_APPROVAL_WAIT');
  } finally {
    for (const c of waiting) try { process.kill(c.pid, 'SIGTERM'); } catch {}
    cleanup(w);
  }
});

test('a host that does not answer ends with exit 4 and tells the agent to ask', async () => {
  const w = await world();
  try {
    const r = rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'down' });
    assert.equal(r.status, 4, r.stderr);
    assert.match(r.stderr, /browser host air is not reachable/);
    assert.match(r.stderr, /Operation timed out/);
    assert.match(r.stderr, /ask the product owner what to do; do not run headless or on this Mac unless they say so/);
    assert.equal(lastLine(r.stderr), 'reason: unreachable');
  } finally { cleanup(w); }
});

test('a host that never finishes logging in ends with exit 4 after BP_SSH_TIMEOUT', async () => {
  const w = await world();
  try {
    // An ssh that says nothing and never returns, like one stuck on a route that drops packets.
    const hang = path.join(w.bin, 'hang-ssh'); const pids = path.join(w.dir, 'hang.pids');
    writeFileSync(hang, `#!/bin/sh\ncase "$*" in *"-O check"*) exit 255;; esac\necho $$ >> "${pids}"\nexec sleep 30\n`); chmodSync(hang, 0o755);
    const start = Date.now();
    const r = rbp(['host'], w, { BP_HOST: 'air', BP_SSH: hang, BP_SSH_TIMEOUT: '700' });
    assert.ok(Date.now() - start < 10000, `bp host took ${Date.now() - start} ms`);
    assert.equal(r.status, 4, r.stderr);
    assert.match(r.stderr, /browser host air is not reachable/);
    assert.equal(lastLine(r.stderr), 'reason: unreachable');
    const hung = readFileSync(pids, 'utf8').trim().split('\n').map(Number);
    assert.equal(hung.length, 1);
    assert.ok(!alive(hung[0]), 'the hung ssh was left running');
  } finally { cleanup(w); }
});

test('bp host gives up after BP_HOST_TIMEOUT with exit 4, and closes the connection it opened', async () => {
  const w = await world();
  try {
    hostBuild(w, 9999);
    // The check on the host hangs: the user at the desktop is never told.
    stub(w, 'stat', 'sleep 4');
    const start = Date.now();
    const r = await rbpAsync(['host'], w, { BP_HOST: 'air', BP_HOST_TIMEOUT: '1500' });
    assert.ok(Date.now() - start < 10000, `bp host took ${Date.now() - start} ms`);
    assert.equal(r.status, 4, r.stdout + r.stderr);
    assert.match(r.stderr, /browser host air is not reachable \(the check did not finish within 1\.5 s\)/);
    assert.equal(lastLine(r.stderr), 'reason: unreachable');
    assert.ok(!existsSync(sock(w)), 'bp host left the connection it opened');
    for (const c of sshCalls(w)) assert.ok(await waitGone(c.pid), `ssh ${c.argv.join(' ')} is still running`);
  } finally { cleanup(w); }
});

test('bp host stopped by SIGINT or SIGTERM closes the connection it opened before it exits', async () => {
  for (const [signal, code] of [['SIGTERM', 143], ['SIGINT', 130]]) {
    const w = await world();
    try {
      hostBuild(w, 9999); stub(w, 'stat', 'sleep 4');
      const { child, done } = rbpStart(['host'], w, { BP_HOST: 'air' });
      assert.ok(await until(() => sshCalls(w).some((c) => /console=/.test(c.argv.at(-1)))), 'the check never started');
      assert.ok(existsSync(sock(w)), 'no connection was open when the signal was sent');
      child.kill(signal);
      const r = await done;
      assert.equal(r.status, code, `${signal}: ${r.stdout}${r.stderr}`);
      assert.ok(!existsSync(sock(w)), `${signal}: bp host left the connection it opened`);
    } finally { cleanup(w); }
  }
});

test('a connection found open that carries nothing any more is replaced by a new one', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999);
    // What is left after this Mac slept or changed network: the local ssh is there and says so, and a command through it never returns.
    writeFileSync(sock(w), 'stuck');
    const start = Date.now();
    const r = rbp(['host'], w, { BP_HOST: 'air', BP_SSH_TIMEOUT: '3000' });
    // The stuck connection keeps the output pipes of the command open for 15 s; bp does not wait for them once its time is up.
    assert.ok(Date.now() - start < 12000, `bp host took ${Date.now() - start} ms`);
    assert.equal(r.status, 0, r.stdout + r.stderr);
    assert.equal(lastLine(r.stdout), 'ok');
    const calls = sshCalls(w).map((c) => (c.argv.includes('-O') ? c.argv[c.argv.indexOf('-O') + 1] : c.argv.includes('-fN') ? 'open' : 'run'));
    assert.deepEqual(calls.slice(0, 4), ['check', 'run', 'exit', 'open'], `the stuck connection was not tried once, ended and opened again: ${calls.join(' ')}`);
    assert.ok(!existsSync(sock(w)), 'the connection bp host opened in its place was left open');
  } finally { cleanup(w); }
});

test('a connection that does not answer the check within BP_SSH_TIMEOUT is left alone, and bp says how to end it', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999);
    writeFileSync(sock(w), 'slow');
    const r = rbp(['host'], w, { BP_HOST: 'air', BP_SSH_TIMEOUT: '700' });
    assert.equal(r.status, 4, r.stdout + r.stderr);
    assert.ok(r.stderr.includes(`ssh -O exit -o ControlPath=${sock(w)} air`), `the message does not say how to end the connection: ${r.stderr}`);
    assert.equal(lastLine(r.stderr), 'reason: unreachable');
    assert.equal(readFileSync(sock(w), 'utf8'), 'slow', 'the socket of a connection that may be alive was removed');
    assert.ok(!sshCalls(w).some((c) => c.argv.includes('-fN')), 'a second connection was opened beside one that may be alive');
  } finally { cleanup(w); }
});

test('an approval link that arrives in two pieces is printed whole', async () => {
  const w = await world();
  try {
    const r = rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check-split' });
    assert.equal(r.status, 3, r.stderr);
    assert.match(r.stderr, /https:\/\/login\.tailscale\.com\/a\/fake0123456789\n/);
  } finally { cleanup(w); }
});

test('a command that meets a Tailscale approval on a connection of its own ends with exit 3 and the link, not a long wait', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '5000' }));
  assert.equal(r.status, 0, r.stderr);
  // The session's connection is gone, and a new login needs an approval: ssh would wait for it for as long as the copy may take.
  rmSync(sock(w));
  const file = path.join(w.dir, 'cv.pdf'); writeFileSync(file, 'x');
  const start = Date.now();
  const u = rbp(['upload', 'about:blank', file], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check' });
  assert.ok(Date.now() - start < 10000, `the upload took ${Date.now() - start} ms`);
  assert.equal(u.status, 3, u.stdout + u.stderr);
  assert.match(u.stderr, /https:\/\/login\.tailscale\.com\/a\/fake0123456789/);
  assert.match(u.stderr, /ask the product owner to open this link, then run the command again/);
  assert.equal(lastLine(u.stderr), 'reason: approval');
});

test('an ssh program that cannot be run says to install OpenSSH or set BP_SSH', async () => {
  const w = await world();
  try {
    const r = rbp(['host'], w, { BP_HOST: 'air', BP_SSH: path.join(w.dir, 'no-such-ssh') });
    assert.equal(r.status, 1, r.stdout + r.stderr);
    assert.match(r.stderr, /could not run .*no-such-ssh/);
    assert.match(r.stderr, /install OpenSSH.* or set BP_SSH/i);
  } finally { cleanup(w); }
});

test('a host where the ssh user is not at the desktop, or with no Chromium, ends with exit 4 and the fix', async () => {
  const w = await world();
  try {
    hostBuild(w, 9999);
    stub(w, 'stat', 'echo root');
    const desk = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(desk.status, 4, desk.stderr);
    assert.match(desk.stderr, /log in at the browser host as/);
    assert.equal(lastLine(desk.stderr), 'reason: no-desktop');
    assert.ok(!existsSync(sock(w)), 'a failed check left the connection it opened');

    atDesktop(w); rmSync(path.join(w.remoteHome, 'Library'), { recursive: true });
    const none = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(none.status, 4, none.stderr);
    assert.match(none.stderr, /no Playwright Chromium/);
    assert.match(none.stderr, /bp host --install/);
    assert.equal(lastLine(none.stderr), 'reason: no-chromium');
    // A build for another arch does not count.
    const other = hostBuild(w, 9999).replace(`chrome-mac-${ARCH}`, `chrome-mac-${ARCH === 'arm64' ? 'x64' : 'arm64'}`);
    rmSync(path.join(w.remoteHome, `Library/Caches/ms-playwright/chromium-9999/chrome-mac-${ARCH}`), { recursive: true });
    mkdirSync(path.dirname(other), { recursive: true }); writeFileSync(other, '#!/bin/sh\n'); chmodSync(other, 0o755);
    assert.equal(lastLine(rbp(['host'], w, { BP_HOST: 'air' }).stderr), 'reason: no-chromium');
  } finally { cleanup(w); }
});

// A Playwright Chromium on the working Mac, as far as --install reads it: the build directory and its Info.plist.
const localBuild = (home, rev, version) => {
  const contents = path.join(home, `Library/Caches/ms-playwright/chromium-${rev}/chrome-mac-${ARCH}/Google Chrome for Testing.app/Contents`);
  mkdirSync(contents, { recursive: true });
  writeFileSync(path.join(contents, 'Info.plist'), `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
\t<key>CFBundleName</key>
\t<string>Google Chrome for Testing</string>
\t<key>CFBundleShortVersionString</key>
\t<string>${version}</string>
</dict>
</plist>
`);
};
// A zip laid out like Chrome for Testing's chrome-mac-<arch>.zip: one top directory chrome-mac-<arch> holding the app, made with ditto.
const cftZip = (w, arch) => {
  const src = path.join(w.dir, 'zip-src', `chrome-mac-${arch}`);
  const macos = path.join(src, 'Google Chrome for Testing.app/Contents/MacOS');
  mkdirSync(macos, { recursive: true });
  const bin = path.join(macos, 'Google Chrome for Testing'); writeFileSync(bin, '#!/bin/sh\necho "Google Chrome for Testing 157.0.1234.5"\n'); chmodSync(bin, 0o755);
  const zip = path.join(w.dir, `chrome-mac-${arch}.zip`);
  const r = spawnSync('ditto', ['-c', '-k', '--keepParent', src, zip], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  return zip;
};
// curl on the browser host: a request to this machine (the port check) goes to the real curl; a download is logged, and saves
// FAKE_ZIP, fails like `curl -f` on a 404 (FAKE_CURL=404), or saves half a file and fails (FAKE_CURL=cut).
const curlStub = (w) => {
  const log = path.join(w.dir, 'curl.log');
  stub(w, 'curl', `case "$*" in *127.0.0.1*) exec /usr/bin/curl "$@";; esac
for a in "$@"; do printf '%s\\n' "$a"; done > "${log}"
out=; prev=; for a in "$@"; do [ "$prev" = -o ] && out=$a; prev=$a; done
case "$FAKE_CURL" in
  404) echo "curl: (22) The requested URL returned error: 404" >&2; exit 22;;
  cut) head -c 1000 "$FAKE_ZIP" > "$out"; echo "curl: (18) transfer closed with 1000 bytes remaining to read" >&2; exit 18;;
esac
cat "$FAKE_ZIP" > "$out"`);
  return () => (existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n') : null);
};

test('host --install downloads the working Mac\'s Chromium version onto a host that has none', async () => {
  const w = await world();
  try {
    atDesktop(w);
    // The browser host is an Intel Mac, whatever this one is, so the build must be the host's arch.
    stub(w, 'uname', 'echo x86_64');
    const curlArgs = curlStub(w);
    const zip = cftZip(w, 'x64');
    localBuild(w.home, 1300, '157.0.1234.5'); localBuild(w.home, 1200, '150.0.1.1');
    const pw = path.join(w.remoteHome, 'Library/Caches/ms-playwright');
    const bin = path.join(pw, 'chromium-1300/chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing');
    const leftovers = () => (existsSync(pw) ? spawnSync('ls', ['-A', pw], { encoding: 'utf8' }).stdout.trim().split('\n').filter(Boolean) : []);

    // Without --install nothing changes: no-chromium, and nothing is downloaded.
    const plain = rbp(['host'], w, { BP_HOST: 'air', FAKE_ZIP: zip });
    assert.equal(plain.status, 4, plain.stderr);
    assert.equal(lastLine(plain.stderr), 'reason: no-chromium');
    assert.equal(curlArgs(), null, 'bp host without --install downloaded something');

    // A download that fails, or stops half way, or a file that is not a zip, leaves nothing where bp host would count it.
    for (const [what, env, text] of [['a 404', { FAKE_CURL: '404' }, /returned error: 404/], ['a cut download', { FAKE_CURL: 'cut' }, /transfer closed/], ['a file that is not a zip', { FAKE_ZIP: BP }, /unpack/]]) {
      const r = rbp(['host', '--install'], w, { BP_HOST: 'air', FAKE_ZIP: zip, ...env });
      assert.equal(r.status, 4, `${what}: ${r.stdout}${r.stderr}`);
      assert.match(r.stderr, text, what);
      assert.match(r.stderr, /could not install Chromium 157\.0\.1234\.5 on browser host air/, what);
      assert.match(r.stderr, /bp host --install again/, what);
      assert.equal(lastLine(r.stderr), 'reason: no-chromium', what);
      assert.deepEqual(leftovers(), [], `${what} left something in ms-playwright`);
      assert.ok(!existsSync(sock(w)), `${what} left the connection it opened`);
    }

    const r = rbp(['host', '--install'], w, { BP_HOST: 'air', FAKE_ZIP: zip });
    assert.equal(r.status, 0, r.stdout + r.stderr);
    const args = curlArgs();
    assert.equal(args.at(-1), 'https://cdn.playwright.dev/builds/cft/157.0.1234.5/mac-x64/chrome-mac-x64.zip');
    assert.ok(args.includes('-f') || args.some((a) => /^-[a-zA-Z]*f/.test(a)), `curl would save an error page: ${args.join(' ')}`);
    assert.ok(args.some((a) => /^-[a-zA-Z]*L/.test(a)), `curl does not follow redirects: ${args.join(' ')}`);
    const out = r.stdout.trim().split('\n');
    assert.match(out[0], /^installing Chromium 157\.0\.1234\.5 \(chromium-1300\) on browser host air/);
    assert.deepEqual(out.slice(1), ['installed chromium-1300 on browser host air', 'host air', `user ${me}`, 'desktop yes', 'chromium chromium-1300', `port ${w.port} free`, 'ok']);
    // Playwright's own layout, with no marker file of Playwright's and nothing left of the download.
    assert.deepEqual(leftovers(), ['chromium-1300']);
    assert.deepEqual(spawnSync('ls', ['-A', path.join(pw, 'chromium-1300')], { encoding: 'utf8' }).stdout.trim().split('\n'), ['chrome-mac-x64']);
    assert.match(spawnSync(bin, ['--version'], { encoding: 'utf8' }).stdout, /157\.0\.1234\.5/);

    // A host with a usable build downloads nothing and says ok, like plain bp host.
    rmSync(path.join(w.dir, 'curl.log'));
    const again = rbp(['host', '--install'], w, { BP_HOST: 'air', FAKE_ZIP: zip });
    assert.equal(again.status, 0, again.stderr);
    assert.doesNotMatch(again.stdout, /install/);
    assert.equal(lastLine(again.stdout), 'ok');
    assert.equal(curlArgs(), null, 'a host with a build downloaded again');
  } finally { cleanup(w); }
});

test('host --install never replaces a build directory already on the host, and needs a Chromium on this Mac', async () => {
  const w = await world();
  try {
    atDesktop(w); stub(w, 'uname', 'echo x86_64');
    const curlArgs = curlStub(w); const zip = cftZip(w, 'x64');
    // This Mac has no Playwright Chromium to take the version from.
    const none = rbp(['host', '--install'], w, { BP_HOST: 'air', FAKE_ZIP: zip });
    assert.equal(none.status, 1, none.stderr);
    assert.match(none.stderr, /this Mac has no Playwright Chromium/);
    assert.match(none.stderr, /npx playwright install chromium/);
    assert.equal(curlArgs(), null);
    // chromium-1300 is there with only an arm64 build, so it does not count for an Intel host, and bp leaves it as it is.
    localBuild(w.home, 1300, '157.0.1234.5');
    const other = path.join(w.remoteHome, 'Library/Caches/ms-playwright/chromium-1300/chrome-mac-arm64/keep');
    mkdirSync(path.dirname(other), { recursive: true }); writeFileSync(other, 'mine');
    const r = rbp(['host', '--install'], w, { BP_HOST: 'air', FAKE_ZIP: zip });
    assert.equal(r.status, 4, r.stderr);
    assert.match(r.stderr, /chromium-1300 is already there/);
    assert.equal(lastLine(r.stderr), 'reason: no-chromium');
    assert.equal(curlArgs(), null, 'bp downloaded into a directory it must not touch');
    assert.equal(readFileSync(other, 'utf8'), 'mine');
    assert.deepEqual(spawnSync('ls', ['-A', path.join(w.remoteHome, 'Library/Caches/ms-playwright')], { encoding: 'utf8' }).stdout.trim().split('\n'), ['chromium-1300']);
  } finally { cleanup(w); }
});

test('help lists host and BP_HOST', async () => {
  const w = await world();
  try {
    const r = rbp(['help'], w);
    assert.match(r.stdout, /^ {2}host\b/m);
    assert.match(r.stdout, /BP_HOST\b/);
    assert.match(r.stdout, /BP_HOST_TIMEOUT/);
    assert.match(r.stdout, /a relative one lives in the session's directory there and is removed by bp kill/);
    // BP_TMP and BP_MAC_ID exist for these tests and are of no use to a person.
    assert.doesNotMatch(r.stdout, /BP_TMP|BP_MAC_ID/);
  } finally { cleanup(w); }
});

test('launch with a browser host starts Chromium there, behind the proxy, and names the host', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const args = path.join(w.dir, 'args.json');
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', FAKE_ARGS: args, BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /up on :\d+ .* host air/);
  const argv = JSON.parse(readFileSync(args, 'utf8'));
  for (const a of [`--remote-debugging-port=${w.port}`, '--use-mock-keychain', '--password-store=basic', '--proxy-server=socks5://127.0.0.1:50123', '--proxy-bypass-list=<-loopback>', `--user-data-dir=${hostProfile(w)}`]) assert.ok(argv.includes(a), `Chromium was started without ${a}: ${argv.join(' ')}`);
  const calls = sshCalls(w);
  assert.ok(calls.some((c) => c.argv.includes('forward') && c.argv.includes(`127.0.0.1:${w.port}:127.0.0.1:${w.port}`)), 'the debug port was not forwarded with the same number');
  assert.ok(calls.some((c) => c.argv.includes('forward') && c.argv.includes('-R') && c.argv.includes('0')), 'no SOCKS path was opened');
  assert.ok(calls.some((c) => /caffeinate -dims /.test(c.argv.at(-1))), 'Chromium was not started through caffeinate -dims');
  const master = calls.find((c) => c.argv.includes('-fN'));
  for (const o of ['ControlMaster=yes', 'ControlPersist=yes', 'ConnectTimeout=10']) assert.ok(master.argv.includes(o), `the session's connection was opened without ${o}: ${master.argv.join(' ')}`);
  const s = readSession(w);
  assert.equal(s.host, 'air'); assert.equal(s.socks, 50123); assert.equal(String(s.port), w.port);
  assert.equal(s.control, sock(w)); assert.equal(s.dir, hostDir(w)); assert.equal(s.profile, hostProfile(w));
  assert.ok(alive(s.pid), 'the session file names a browser that is not running');
  assert.equal(pgid(s.pid), s.pid, 'the browser does not lead its own process group');
  assert.deepEqual(JSON.parse(readFileSync(path.join(hostDir(w), 'owner'), 'utf8')), { mac: MAC, port: Number(w.port), pid: s.pid });
  // Every other command talks to the port as before.
  const shot = rbp(['shot', 'about:blank', path.join(w.dir, 'a.png')], w, { BP_HOST: 'air' });
  assert.equal(shot.status, 0, shot.stderr);
});

test('launch --headless with a browser host runs on this Mac and runs no ssh', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  const r = launched(w, rbp(['launch', '--headless', '--profile', path.join(w.dir, 'profile')], w, { BP_HOST: 'air', BP_CHROME: fakeBuild(w.dir, 1), BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /up on :\d+ pid \d+/);
  assert.doesNotMatch(r.stdout, /host air/);
  assert.ok(!existsSync(w.log), 'a headless launch ran ssh');
  assert.ok(!existsSync(sessionFile(w)), 'a headless launch wrote a remote session file');
});

test('launch refuses a port another browser holds on the host, and tells its own earlier session apart', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  // Something that is not this Mac's browser holds the port on the host. It closes every connection, so no http answer comes from it.
  const srv = createTcpServer((c) => c.destroy()); await new Promise((r) => srv.listen(Number(w.port), '127.0.0.1', r));
  try {
    const r = await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' });
    assert.equal(r.status, 4, r.stderr);
    assert.match(r.stderr, /pick another BP_PORT/);
    assert.equal(lastLine(r.stderr), 'reason: port-taken');
    assert.ok(!existsSync(sock(w)), 'a refused launch left the connection it opened');
    assert.ok(!sshCalls(w).some((c) => /caffeinate/.test(c.argv.at(-1))), 'a refused launch started a browser');
    const h = await rbpAsync(['host'], w, { BP_HOST: 'air' });
    assert.equal(h.status, 4, h.stderr);
    assert.equal(lastLine(h.stderr), 'reason: port-taken');
  } finally { await new Promise((r) => srv.close(r)); }

  const first = launched(w, await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(first.status, 0, first.stderr);
  const { pid } = readSession(w);
  rmSync(sessionFile(w));
  const again = await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' });
  assert.equal(again.status, 4, again.stderr);
  assert.match(again.stderr, /an earlier session of this Mac is still running .* bp kill/);
  assert.equal(lastLine(again.stderr), 'reason: own-session');
  assert.ok(alive(pid), 'a refused launch touched the browser already there');
  const h = await rbpAsync(['host'], w, { BP_HOST: 'air' });
  assert.equal(h.status, 4, h.stderr);
  assert.equal(lastLine(h.stderr), 'reason: own-session');
});

test('launch falls back to the next build on the host when the newest cannot take a screenshot', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w);
  hostBuild(w, 9999, { FAKE_SHOT: 'hang', FAKE_PRODUCT: 'FakeChrome/160' }); hostBuild(w, 1200, { FAKE_PRODUCT: 'FakeChrome/156' });
  // The newest build never answers, so every ms of the limit is waited out; the next build must then come up within the same limit.
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '2500' }));
  // The older build could only take the port because the newer one was stopped first.
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /browser FakeChrome\/156 host air/);
  assert.match(r.stderr, /chromium-9999.*FakeChrome\/160 never answered Page\.captureScreenshot.*trying the next Chromium/s);
});

test('a browser that starts but cannot take a screenshot mentions the locked screen', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999, { FAKE_SHOT: 'hang' });
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '700' }));
  assert.equal(r.status, 1, r.stderr);
  assert.match(r.stderr, /no Chromium came up able to take a screenshot/);
  assert.match(r.stderr, /locked screen or a closed lid/);
  assert.ok(!existsSync(sessionFile(w)) && !existsSync(hostDir(w)) && !existsSync(sock(w)), 'a failed launch left its session behind');
});

// The fake browsers of this world's port that still run, whoever started them.
const browsersOn = (w) => spawnSync('/usr/bin/pgrep', ['-f', `fake-chromium.*remote-debugging-port=${w.port}( |$)`], { encoding: 'utf8' }).stdout.trim().split('\n').filter(Boolean).map(Number);
const noBrowserOn = async (w) => { for (let i = 0; i < 60 && browsersOn(w).length; i++) await sleep(50); for (const pid of browsersOn(w)) w.pids.push(pid); return !browsersOn(w).length; };

test('a launch whose start is cut off after the browser came up leaves no browser, no session directory and no connection', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  // The ssh command that starts the browser dies right after the browser's process started, as when the connection drops there.
  // (The host's ps is slow when asked for the group, so the command is still running when it is cut off.)
  stub(w, 'ps', 'case "$*" in *pgid=*) sleep 0.5;; esac\nexec /bin/ps "$@"');
  stub(w, 'caffeinate', 'kill -9 "$FAKE_SSH_PID"\nwhile [ "${1#-}" != "$1" ]; do shift; done\nexec "$@"');
  const r = await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' });
  assert.equal(r.status, 4, r.stdout + r.stderr);
  assert.match(r.stderr, /starting the browser failed/);
  assert.equal(lastLine(r.stderr), 'reason: unreachable');
  assert.ok(await noBrowserOn(w), 'the failed launch left its browser running on the host');
  assert.ok(!existsSync(hostDir(w)) && !existsSync(sock(w)) && !existsSync(sessionFile(w)), 'the failed launch left its session directory, connection or session file');
});

test('a browser that does not lead its own process group on the host fails the launch and is ended with its children', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  // The host's sh has no job control: dash without a terminal leaves a background job in the group of the shell that started it.
  stub(w, 'sh', 'exec /bin/dash "$@"');
  // The browser has a child of its own, which must go with it. The host's ps is slow when asked for the group, so the child is there by
  // the time bp looks.
  stub(w, 'ps', 'case "$*" in *pgid=*) sleep 0.5;; esac\nexec /bin/ps "$@"');
  const kid = path.join(w.dir, 'kid.pid');
  stub(w, 'caffeinate', `while [ "\${1#-}" != "$1" ]; do shift; done\nsleep 600 &\necho $! > "${kid}"\nexec "$@"`);
  const r = await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' });
  if (existsSync(kid)) w.pids.push(Number(readFileSync(kid, 'utf8')));
  assert.equal(r.status, 1, r.stdout + r.stderr);
  assert.match(r.stderr, /did not get a process group of its own/);
  assert.match(r.stderr, /run the command again/);
  assert.ok(await noBrowserOn(w), 'the browser was left running on the host');
  assert.ok(await waitGone(Number(readFileSync(kid, 'utf8'))), 'a child of the browser was left running on the host');
  assert.ok(!existsSync(hostDir(w)) && !existsSync(sock(w)) && !existsSync(sessionFile(w)), 'the failed launch left its session directory, connection or session file');
});

test('a launch stopped by SIGTERM stops the browser it started on the host and leaves nothing there', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999, { FAKE_SHOT: 'hang' });
  // The browser is up and the launch waits for its first screenshot, which never comes.
  const { child, done } = rbpStart(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '15000' });
  assert.ok(await until(() => existsSync(path.join(hostDir(w), 'owner')) && portAnswers(w.port)), 'the browser never came up');
  for (const pid of browsersOn(w)) w.pids.push(pid);
  child.kill('SIGTERM');
  const r = await done;
  assert.equal(r.status, 143, r.stdout + r.stderr);
  assert.ok(await noBrowserOn(w), 'the interrupted launch left its browser running on the host');
  assert.ok(!existsSync(hostDir(w)) && !existsSync(sock(w)) && !existsSync(sessionFile(w)), 'the interrupted launch left its session directory, connection or session file');
});

test('launch opens a connection of its own in place of one it found open with no session behind it', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  // Left by a bp host that was killed: it would end by itself and take the session's two paths with it.
  writeFileSync(sock(w), 'left by a check');
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '5000' }));
  assert.equal(r.status, 0, r.stderr);
  const calls = sshCalls(w); const open = calls.findIndex((c) => c.argv.includes('-fN'));
  assert.ok(open > 0 && calls.slice(0, open).some((c) => c.argv.includes('exit')), 'the connection found open was not ended before a new one was opened');
  assert.ok(calls[open].argv.includes('ControlPersist=yes'), 'the session did not get a connection that lives as long as it does');
  assert.ok(calls.findIndex((c) => c.argv.includes('forward')) > open, 'the two paths were opened on the connection that was found, not on the new one');
});

test('kill stops only the browser this session started, and cleans up', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  // Another session's browser on the same host, on another port.
  const other = await freePort();
  const stranger = spawn(process.execPath, [FAKE_CHROMIUM, `--remote-debugging-port=${other}`], { stdio: 'ignore', detached: true }); w.pids.push(stranger.pid);
  const r = launched(w, await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(r.status, 0, r.stderr);
  const { pid } = readSession(w);
  const k = await rbpAsync(['kill'], w, { BP_HOST: 'air' });
  assert.equal(k.status, 0, k.stderr);
  assert.match(k.stdout, /air/);
  assert.ok(await waitGone(pid), 'kill left this session\'s browser running');
  assert.ok(alive(stranger.pid), 'kill stopped a browser it did not start');
  assert.ok(!existsSync(sessionFile(w)) && !existsSync(sock(w)) && !existsSync(hostDir(w)), 'kill left the session file, the connection or the session directory');
});

test('kill works with no session file, by the owner mark', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const r = launched(w, await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(r.status, 0, r.stderr);
  const { pid } = readSession(w);
  rmSync(sessionFile(w)); rmSync(sock(w));
  const k = await rbpAsync(['kill'], w, { BP_HOST: 'air' });
  assert.equal(k.status, 0, k.stderr);
  assert.equal(k.stdout, `killed Chromium on ${w.port} at browser host air\n`);
  assert.ok(await waitGone(pid), 'kill did not find the browser by its mark');
  // Nothing on this Mac was signalled, so the owner mark on the host is what ended it.
  assert.ok(!pkills(w).some((l) => l.startsWith('pkill')), `kill used pkill on this Mac: ${pkills(w).join('; ')}`);
  assert.ok(sshCalls(w).some((c) => /owned\(\)/.test(c.argv.at(-1)) && /kill -s TERM/.test(c.argv.at(-1))), 'no stop by the owner mark ran on the host');
  assert.ok(!existsSync(hostDir(w)) && !existsSync(sock(w)), 'kill left the session directory or a connection');
});

test('kill never signals a process whose command line lacks this session\'s port, even when the mark names it', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w);
  const sleeper = spawn('sleep', ['30'], { stdio: 'ignore', detached: true }); w.pids.push(sleeper.pid);
  mkdirSync(hostDir(w)); writeFileSync(path.join(hostDir(w), 'owner'), JSON.stringify({ mac: MAC, port: Number(w.port), pid: sleeper.pid }));
  const k = await rbpAsync(['kill'], w, { BP_HOST: 'air' });
  assert.equal(k.status, 0, k.stderr);
  assert.match(k.stdout, /no browser/);
  await sleep(200);
  assert.ok(alive(sleeper.pid), 'kill signalled a process it did not start');
});

test('kill with an unreachable host removes the local session and says the browser may still run there', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const r = launched(w, await rbpAsync(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(r.status, 0, r.stderr);
  const k = await rbpAsync(['kill'], w, { FAKE_SSH_MODE: 'down' });
  assert.equal(k.status, 4, k.stderr);
  assert.match(k.stderr, /may still be running on air/);
  assert.equal(lastLine(k.stderr), 'reason: unreachable');
  assert.ok(!existsSync(sessionFile(w)), 'the session file was kept');
  assert.ok(!existsSync(sock(w)), 'the connection of the session was left open');
});

test('kill with no session file ends the browser on this Mac and never asks the browser host', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  // The headless run an agent falls back to when the host is down, and the same with the host up.
  for (const mode of ['down', 'ok']) {
    const b = await localBrowser(w);
    const k = await rbpAsync(['kill'], w, { BP_HOST: 'air', FAKE_SSH_MODE: mode });
    assert.equal(k.status, 0, `${mode}: ${k.stderr}`);
    assert.equal(k.stdout, `killed Chromium on ${w.port}\n`, mode);
    assert.equal(k.stderr, '', mode);
    assert.ok(!existsSync(w.log), `${mode}: kill of a browser on this Mac ran ssh`);
    assert.ok(await waitGone(b.pid), `${mode}: the browser on this Mac is still running`);
  }
});

test('a config.json bp cannot read does not stop kill from ending the browser on this Mac', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  mkdirSync(path.join(w.home, '.compose')); writeFileSync(path.join(w.home, '.compose/config.json'), '{"browser_host": "air",');
  const b = await localBrowser(w);
  const k = await rbpAsync(['kill'], w);
  assert.equal(k.status, 0, k.stderr);
  assert.equal(k.stdout, `killed Chromium on ${w.port}\n`);
  assert.ok(await waitGone(b.pid), 'the browser on this Mac is still running');
  // With a session file bp cannot read either, the browser on this Mac still goes, and the config is then named as what to fix.
  writeFileSync(sessionFile(w), 'not json');
  const b2 = await localBrowser(w);
  const k2 = await rbpAsync(['kill'], w);
  assert.equal(k2.status, 1, k2.stderr);
  assert.match(k2.stdout, /killed Chromium on/);
  assert.match(k2.stderr, /cannot read the browser host from .*config\.json/);
  assert.ok(await waitGone(b2.pid), 'the browser on this Mac is still running');
  assert.ok(!existsSync(w.log), 'ssh ran');
});

test('one kill ends a stale session of the host and a browser on this Mac on the same port', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  // A session file and its directory on the host are left from a session whose browser is gone, and a browser runs on this Mac's port.
  ready(w); writeSessionFile(w); mkdirSync(path.join(hostDir(w), 'uploads'), { recursive: true });
  const b = await localBrowser(w);
  const k = await rbpAsync(['kill'], w, { BP_HOST: 'air' });
  assert.equal(k.status, 0, k.stderr);
  assert.deepEqual(k.stdout.trim().split('\n'), [`no browser of this session on ${w.port} at browser host air`, `killed Chromium on ${w.port}`]);
  assert.ok(await waitGone(b.pid), 'the browser on this Mac is still running');
  assert.ok(!existsSync(sessionFile(w)) && !existsSync(sock(w)) && !existsSync(hostDir(w)), 'kill left the session file, the connection or the session directory');
  // The same with a host that does not answer: the browser on this Mac goes, and the command still says the host could not be asked.
  writeSessionFile(w);
  const b2 = await localBrowser(w);
  const down = await rbpAsync(['kill'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'down' });
  assert.equal(down.status, 4, down.stderr);
  assert.match(down.stdout, /killed Chromium on/);
  assert.match(down.stderr, /may still be running on air/);
  assert.ok(await waitGone(b2.pid), 'the browser on this Mac is still running');
});

test('kill that meets a Tailscale approval keeps the session file, so the next kill still knows the host', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); writeSessionFile(w); mkdirSync(hostDir(w));
  // BP_HOST is not set: the host is known from the session file alone.
  const k = rbp(['kill'], w, { FAKE_SSH_MODE: 'check' });
  assert.equal(k.status, 3, k.stderr);
  assert.match(k.stderr, /https:\/\/login\.tailscale\.com\/a\//);
  assert.match(k.stderr, /run bp kill again/);
  assert.equal(lastLine(k.stderr), 'reason: approval');
  assert.ok(existsSync(sessionFile(w)), 'an approval request dropped the session file');
  rmSync(w.log);
  const again = rbp(['kill'], w);
  assert.equal(again.status, 0, again.stderr);
  assert.match(again.stdout, /at browser host air/);
  assert.ok(sshCalls(w).length && sshCalls(w).every((c) => c.argv.includes('air')), 'the second kill did not go to the host the session file names');
  assert.ok(!existsSync(sessionFile(w)) && !existsSync(hostDir(w)), 'kill left the session file or the session directory');
});

// What FAKE_SSH_ON_FORWARD runs: in the fake world the browser listens on this Mac, so "the forward is back" is a fake Chromium that
// starts on the port. It returns once the port answers and leaves the browser's pid in a file for cleanup.
const browserOnForward = (w) => {
  const script = path.join(w.dir, 'on-forward.sh'); const pidFile = path.join(w.dir, 'browser.pid');
  writeFileSync(script, `"${process.execPath}" "${FAKE_CHROMIUM}" --remote-debugging-port=${w.port} --fake-host </dev/null >/dev/null 2>&1 &
echo $! > "${pidFile}"
i=0; while ! curl -s -o /dev/null "http://127.0.0.1:${w.port}/json/version" && [ $i -lt 100 ]; do sleep 0.05; i=$((i+1)); done
`);
  return { script: `sh '${script}'`, pid: () => (existsSync(pidFile) ? Number(readFileSync(pidFile, 'utf8')) : 0) };
};
const forwardsR = (w, n) => sshCalls(w).filter((c) => c.argv.includes('forward') && c.argv[c.argv.indexOf('-R') + 1] === n);

test('a tab command reopens a lost connection once, on the same proxy port, and goes on', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  writeSessionFile(w);
  const fwd = browserOnForward(w);
  const r = rbp(['list'], w, { BP_HOST: 'air', FAKE_SSH_ON_FORWARD: fwd.script });
  if (fwd.pid()) w.pids.push(fwd.pid());
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stdout.trim().split('\n').filter((l) => l.startsWith('page')).length, 1, r.stdout);
  assert.equal(forwardsR(w, '50123').length, 1, 'the SOCKS path was not asked for again on the stored port, exactly once');
  assert.equal(forwardsR(w, '0').length, 0, 'the reconnect let ssh pick a new SOCKS port the running browser does not know');
  assert.ok(sshCalls(w).some((c) => c.argv.includes('-fN')), 'no shared connection was opened');
  // The connection is back, so the next command needs no reconnect.
  const calls = sshCalls(w).length;
  const again = rbp(['list'], w, { BP_HOST: 'air' });
  assert.equal(again.status, 0, again.stderr);
  assert.equal(sshCalls(w).length, calls, 'a command with a live browser ran ssh');
});

// goal hands the browser to jev, which attaches by itself; a stub `uv` stands in for it and leaves a mark that it was started.
const jevStub = (w) => {
  const dir = path.join(w.dir, 'jev-bin'); mkdirSync(dir); const mark = path.join(w.dir, 'jev-started');
  writeFileSync(path.join(dir, 'uv'), `#!/bin/sh\necho "$BU_CDP_URL" > "${mark}"\necho 'JEV_RESULT {"status": "done"}'\n`); chmodSync(path.join(dir, 'uv'), 0o755);
  return { env: { JEV_DIR: w.dir, PATH: `${dir}:${process.env.PATH}` }, mark };
};

test('goal reopens a lost connection before it starts jev, and does not start it when the session is lost', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  const jev = jevStub(w);
  // No session file: jev starts at once, as before, with no browser and no ssh.
  const plain = rbp(['goal', 'https://example.com', 'Read the heading.'], w, { BP_HOST: 'air', ...jev.env });
  assert.equal(plain.status, 0, plain.stderr);
  assert.ok(existsSync(jev.mark) && !existsSync(w.log), 'without a session file goal did not start jev at once, or ran ssh');
  rmSync(jev.mark);
  // A lost session that cannot be reopened: exit 4 with what to do, and jev is never started.
  writeSessionFile(w);
  const lost = rbp(['goal', 'https://example.com', 'Read the heading.'], w, { BP_HOST: 'air', FAKE_SSH_SOCKS_TAKEN: '1', ...jev.env });
  assert.equal(lost.status, 4, lost.stderr);
  assert.match(lost.stderr, /session on air was lost/);
  assert.match(lost.stderr, /bp kill, then bp launch/);
  assert.equal(lastLine(lost.stderr), 'reason: lost');
  assert.ok(!existsSync(jev.mark), 'jev was started for a lost session');
  // A lost connection that reopens: jev starts against the browser that answers again.
  rmSync(w.log, { force: true });
  const fwd = browserOnForward(w);
  const r = rbp(['goal', 'https://example.com', 'Read the heading.'], w, { BP_HOST: 'air', FAKE_SSH_ON_FORWARD: fwd.script, ...jev.env });
  if (fwd.pid()) w.pids.push(fwd.pid());
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /JEV_RESULT/);
  assert.equal(readFileSync(jev.mark, 'utf8').trim(), `http://127.0.0.1:${w.port}`);
  assert.equal(forwardsR(w, '50123').length, 1, 'goal did not reopen the SOCKS path on the stored port, exactly once');
});

test('a session that cannot be reopened ends with exit 4 and says how to start a new one', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  writeSessionFile(w);
  for (const env of [{ FAKE_SSH_SOCKS_TAKEN: '1' }, { FAKE_SSH_MODE: 'down' }]) {
    const r = rbp(['list'], w, { BP_HOST: 'air', ...env });
    assert.equal(r.status, 4, `${JSON.stringify(env)}: ${r.stderr}`);
    assert.match(r.stderr, /session on air was lost/);
    assert.match(r.stderr, /bp kill, then bp launch/);
    assert.doesNotMatch(r.stderr, /do not run headless/, 'the lost message carries the unreachable one\'s advice');
    assert.equal(lastLine(r.stderr), 'reason: lost');
    assert.ok(!existsSync(sock(w)), 'a failed reconnect left the connection it opened');
  }
  // An approval request keeps its link and exit 3: once it is approved, the same command brings the session back.
  const a = rbp(['list'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check' });
  assert.equal(a.status, 3, a.stderr);
  assert.match(a.stderr, /https:\/\/login\.tailscale\.com\/a\//);
  assert.equal(lastLine(a.stderr), 'reason: approval');
  assert.ok(existsSync(sessionFile(w)), 'an approval request dropped the session');
});

test('a session file that is not JSON, or names another host, is a lost session, and kill still cleans it up', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w);
  const precious = path.join(w.dir, 'precious'); const other = `${w.dir}/bp-session-${MAC}-1${w.port}`;
  for (const d of [precious, other]) { mkdirSync(d); writeFileSync(path.join(d, 'keep'), 'x'); }
  for (const [what, write] of [['not JSON', () => writeFileSync(sessionFile(w), '{"host": "air",')],
    ['another host', () => writeSessionFile(w, { host: 'mini' })],
    ['a host ssh would read as an option', () => writeSessionFile(w, { host: '-oProxyCommand=touch /tmp/bp-pwned' })],
    // The directory goes into rm -rf on the host, so only the exact form <root>/bp-session-<id>-<this port> is ever used.
    ['a directory that is not a session directory', () => writeSessionFile(w, { dir: precious })],
    ['a directory that climbs out of a session directory', () => writeSessionFile(w, { dir: `${hostDir(w)}/../precious` })],
    ['the session directory of another port', () => writeSessionFile(w, { dir: `${w.dir}/bp-session-${MAC}-1${w.port}` })],
    ['no directory', () => writeSessionFile(w, { dir: undefined })]]) {
    write(); rmSync(w.log, { force: true });
    const r = rbp(['list'], w, { BP_HOST: 'air' });
    assert.equal(r.status, 4, `${what}: ${r.stderr}`);
    assert.match(r.stderr, /bp kill, then bp launch/, what);
    assert.equal(lastLine(r.stderr), 'reason: lost', what);
    assert.ok(!existsSync(w.log), `${what}: the tab command ran ssh`);
    const k = rbp(['kill'], w, { BP_HOST: 'air' });
    assert.equal(k.status, 0, `${what}: ${k.stderr}`);
    assert.ok(!existsSync(sessionFile(w)), `${what}: kill left the session file`);
    assert.ok(sshCalls(w).every((c) => !c.argv.some((a) => a.startsWith('-oProxyCommand'))), `${what}: kill passed the stored host to ssh`);
    assert.ok(existsSync(path.join(precious, 'keep')) && existsSync(path.join(other, 'keep')), `${what}: kill removed a directory that is not this session's`);
  }
  // With no browser host at all, kill still removes a session file it cannot read.
  writeFileSync(sessionFile(w), 'not json');
  const k = rbp(['kill'], w, { BP_HOST: '' });
  assert.equal(k.status, 0, k.stderr);
  assert.ok(!existsSync(sessionFile(w)), 'kill with no browser host left the session file');
});

test('upload copies the file to the host first and sets the input to the copy', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const cdp = path.join(w.dir, 'cdp.log');
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', FAKE_LOG: cdp, BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(r.status, 0, r.stderr);
  const file = path.join(w.dir, 'my "cv" final.pdf'); const bytes = Buffer.from(Array.from({ length: 300000 }, (_, i) => (i * 7) & 255));
  writeFileSync(file, bytes);
  const u = rbp(['upload', 'about:blank', file], w, { BP_HOST: 'air' });
  assert.equal(u.status, 0, u.stderr);
  assert.match(u.stdout, /file set/);
  const set = readFileSync(cdp, 'utf8').trim().split('\n').map((l) => JSON.parse(l)).find((m) => m.method === 'DOM.setFileInputFiles');
  assert.ok(set, 'the file input was never set');
  assert.equal(set.params.files[0], `${hostDir(w)}/uploads/my "cv" final.pdf`);
  assert.ok(readFileSync(set.params.files[0]).equals(bytes), 'the copy on the host has other bytes than the file');
});

test('an upload to a host that does not answer ends with exit 4, not a crash', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w); hostBuild(w, 9999);
  const r = launched(w, rbp(['launch'], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '3000' }));
  assert.equal(r.status, 0, r.stderr);
  // Larger than a pipe holds, so the copy is still writing when ssh exits without reading it.
  const file = path.join(w.dir, 'big.bin'); writeFileSync(file, Buffer.alloc(4 << 20, 1));
  const u = rbp(['upload', 'about:blank', file], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'down' });
  assert.equal(u.status, 4, u.stderr);
  assert.doesNotMatch(u.stderr, /EPIPE|node:internal|at .*\.mjs:\d+/);
  assert.match(u.stderr, /could not copy .*big\.bin to browser host air/);
  assert.equal(lastLine(u.stderr), 'reason: unreachable');
});

test('launch --ext copies the extension to the host and loads the copy, for every build it tries', async (t) => {
  const w = await world(); t.after(() => cleanup(w));
  ready(w);
  // The newest build cannot take a screenshot, so it is stopped (which removes the session directory) and the next one is tried.
  hostBuild(w, 9999, { FAKE_SHOT: 'hang' }); hostBuild(w, 1200);
  const ext = path.join(w.dir, 'my ext'); mkdirSync(ext); writeFileSync(path.join(ext, 'manifest.json'), '{"manifest_version": 3, "name": "x", "version": "1"}');
  const args = path.join(w.dir, 'args.json');
  const r = launched(w, rbp(['launch', '--ext', ext], w, { BP_HOST: 'air', FAKE_ARGS: args, BP_SHOT_TIMEOUT: '2500' }));
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stderr, /trying the next Chromium/);
  const copy = `${hostDir(w)}/ext/my ext`;
  assert.ok(JSON.parse(readFileSync(args, 'utf8')).includes(`--load-extension=${copy}`), 'the browser was not given the copy on the host');
  assert.ok(existsSync(`${copy}/manifest.json`), 'the second build was started without the extension on the host');
  // A launch that fails removes what it copied.
  const k = rbp(['kill'], w, { BP_HOST: 'air' }); assert.equal(k.status, 0, k.stderr);
  const bad = rbp(['launch', '--ext', path.join(w.dir, 'nothing here')], w, { BP_HOST: 'air', BP_SHOT_TIMEOUT: '700' });
  assert.equal(bad.status, 1, bad.stderr);
  assert.match(bad.stderr, /nothing here/);
  assert.ok(!existsSync(hostDir(w)) && !existsSync(sock(w)), 'a failed --ext launch left its session directory or connection');
});

test('remote() keeps its 30 s limit when a caller passes timeout: undefined', async () => {
  const code = `const seen = []; const o = globalThis.setTimeout; globalThis.setTimeout = (f, ms, ...a) => { seen.push(ms); return o(f, ms, ...a); };
const m = await import(${JSON.stringify(path.resolve(import.meta.dirname, '../bin/remote.mjs'))});
await m.remote('air', '1', 'true', { timeout: undefined }); console.log(JSON.stringify(seen));`;
  const r = spawnSync(process.execPath, ['--input-type=module', '-e', code], { encoding: 'utf8', env: { ...process.env, BP_SSH: '/usr/bin/true' } });
  assert.equal(r.status, 0, r.stderr);
  assert.ok(JSON.parse(r.stdout).includes(30000), `no 30 s timer was set: ${r.stdout}`);
});

// The real thing: BP_TEST_HOST names a Mac that can show a browser. It opens a window there for a few seconds and none on this Mac.
test('a real browser host: launch, a page from this Mac, click, shot, upload, kill, launch --ext', { skip: !process.env.BP_TEST_HOST && 'set BP_TEST_HOST to run' }, async (t) => {
  const port = process.env.BP_PORT || '9797';
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-real-')); t.after(() => rmSync(dir, { recursive: true, force: true }));
  const page = '<!doctype html><title>start</title><button onclick="document.title=\'clicked\'" style="font-size:40px">Press me</button><input type=file>';
  const web = createServer((req, res) => { res.setHeader('content-type', 'text/html'); res.end(page); });
  await new Promise((r) => web.listen(0, '127.0.0.1', r)); t.after(() => web.close());
  const url = `http://localhost:${web.address().port}/`;
  const env = { ...process.env, BP_HOST: process.env.BP_TEST_HOST, BP_PORT: port, BP_SSH: undefined, BP_CHROME: undefined, BP_HEADLESS: undefined };
  const run = (args) => new Promise((resolve) => {
    const c = spawn(process.execPath, [BP, ...args], { cwd: dir, env }); let stdout = ''; let stderr = '';
    c.stdout.on('data', (d) => { stdout += d; }); c.stderr.on('data', (d) => { stderr += d; }); c.on('close', (status) => resolve({ status, stdout, stderr }));
  });
  let up = false; t.after(async () => { if (up) await run(['kill']); });
  const l = await run(['launch', url]);
  assert.equal(l.status, 0, l.stdout + l.stderr);
  up = true;
  assert.match(l.stdout, new RegExp(`host ${process.env.BP_TEST_HOST}`));
  const origin = await run(['eval', url, 'location.origin']);
  assert.equal(origin.stdout.trim(), `http://localhost:${web.address().port}`, origin.stderr);
  const click = await run(['clicktext', url, 'Press me']);
  assert.equal(click.status, 0, click.stderr);
  const title = await run(['eval', url, 'document.title']);
  assert.equal(title.stdout.trim(), 'clicked', title.stderr);
  const png = path.join(dir, 'shot.png');
  const shot = await run(['shot', url, png]);
  assert.equal(shot.status, 0, shot.stderr);
  assert.ok(statSync(png).size > 1000, `the screenshot is only ${statSync(png).size} bytes`);
  const file = path.join(dir, 'my "cv" final.txt'); writeFileSync(file, 'hello from the working Mac\n');
  const up1 = await run(['upload', url, file]);
  assert.equal(up1.status, 0, up1.stderr);
  const picked = await run(['eval', url, 'document.querySelector("input[type=file]").files[0].name + " " + document.querySelector("input[type=file]").files[0].size']);
  assert.equal(picked.stdout.trim(), `my "cv" final.txt ${statSync(file).size}`, picked.stderr);
  const k = await run(['kill']);
  assert.equal(k.status, 0, k.stderr);
  up = false;
  const h = await run(['host']);
  assert.equal(h.status, 0, h.stderr);
  assert.match(h.stdout, new RegExp(`^port ${port} free$`, 'm'));
  // A minimal MV3 extension from this Mac: its service worker runs in the browser on the host.
  const ext = path.join(dir, 'tiny ext'); mkdirSync(ext);
  writeFileSync(path.join(ext, 'manifest.json'), JSON.stringify({ manifest_version: 3, name: 'bp remote test', version: '1', background: { service_worker: 'sw.js' } }));
  writeFileSync(path.join(ext, 'sw.js'), 'self.addEventListener("install", () => {});\n');
  const e = await run(['launch', '--ext', ext, 'about:blank']);
  assert.equal(e.status, 0, e.stdout + e.stderr);
  up = true;
  let workers = '';
  for (let i = 0; i < 20 && !/^service_worker\s+\S+\s+chrome-extension:\/\//m.test(workers); i++) { await sleep(500); workers = (await run(['list'])).stdout; }
  assert.match(workers, /^service_worker\s+\S+\s+chrome-extension:\/\//m, `no extension service worker in bp list:\n${workers}`);
  const k2 = await run(['kill']);
  assert.equal(k2.status, 0, k2.stderr);
  up = false;
});
