import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, chmodSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const BP = path.resolve(import.meta.dirname, '../bin/bp.mjs');
const FAKE_SSH = path.resolve(import.meta.dirname, '../fixtures/fake-ssh.mjs');
const FAKE_CHROMIUM = path.resolve(import.meta.dirname, '../fixtures/fake-chromium.mjs');
const ARCH = process.arch === 'arm64' ? 'arm64' : 'x64';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

// A working Mac and a browser host, both in temp directories: HOME is the working Mac's, FAKE_SSH_HOME the host's.
// Each test gets its own port, so no two tests share a control path in /tmp.
let nextPort = 47310 + (process.pid % 500) * 4;
const world = () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-remote-'));
  const w = { dir, home: path.join(dir, 'mac'), remoteHome: path.join(dir, 'host'), bin: path.join(dir, 'stubs'), log: path.join(dir, 'ssh.log'), port: String(nextPort++) };
  for (const d of [w.home, w.remoteHome, w.bin]) mkdirSync(d);
  return w;
};
const cleanup = (w) => { rmSync(`/tmp/bp-ssh-${w.port}.sock`, { force: true }); rmSync(w.dir, { recursive: true, force: true }); };
// bp with the fake ssh; BP_HOST and COMPOSE_CONFIG are cleared so the developer's own setting never reaches a test.
const rbp = (args, w, env = {}) => spawnSync(process.execPath, [BP, ...args], { cwd: w.dir, encoding: 'utf8', timeout: 20000, env: { ...process.env,
  BP_HOST: undefined, COMPOSE_CONFIG: undefined, BP_PORT: w.port, BP_SSH: FAKE_SSH, BP_SSH_TIMEOUT: '1500', BP_APPROVAL_WAIT: '0',
  HOME: w.home, FAKE_SSH_HOME: w.remoteHome, FAKE_SSH_LOG: w.log, FAKE_SSH_PATH: w.bin, ...env } });
const sshCalls = (w) => (existsSync(w.log) ? readFileSync(w.log, 'utf8').trim().split('\n').map((l) => JSON.parse(l)) : []);
const lastLine = (s) => s.trim().split('\n').pop();
// A Playwright Chromium on the browser host: the path bp looks for, as a script that runs the fake Chromium.
const fakeBuild = (remoteHome, rev) => {
  const macos = path.join(remoteHome, `Library/Caches/ms-playwright/chromium-${rev}/chrome-mac-${ARCH}/Google Chrome for Testing.app/Contents/MacOS`);
  mkdirSync(macos, { recursive: true });
  const bin = path.join(macos, 'Google Chrome for Testing');
  writeFileSync(bin, `#!/bin/sh\nexec "${process.execPath}" "${FAKE_CHROMIUM}" "$@"\n`); chmodSync(bin, 0o755);
  return bin;
};
const stub = (w, name, script) => { const f = path.join(w.bin, name); writeFileSync(f, `#!/bin/sh\n${script}\n`); chmodSync(f, 0o755); };
// The desktop belongs to the ssh user, whoever sits at this machine's console.
const atDesktop = (w) => stub(w, 'stat', 'id -un');
const me = spawnSync('id', ['-un'], { encoding: 'utf8' }).stdout.trim();

test('with no browser host, bp host says so and runs no ssh', () => {
  const w = world();
  try {
    const r = rbp(['host'], w);
    assert.equal(r.status, 0, r.stderr);
    assert.match(r.stdout, /no browser host/);
    assert.ok(!existsSync(w.log), 'bp ran ssh with no browser host set');
  } finally { cleanup(w); }
});

test('BP_HOST overrides config.json, and an empty BP_HOST means none', () => {
  const w = world();
  try {
    mkdirSync(path.join(w.home, '.compose'));
    writeFileSync(path.join(w.home, '.compose/config.json'), JSON.stringify({ browser_host: 'air' }));
    atDesktop(w); fakeBuild(w.remoteHome, 9999);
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

test('a host name that ssh would read as an option is refused before any ssh runs', () => {
  const w = world();
  try {
    for (const bad of ['-oProxyCommand=x', 'a b']) {
      const r = rbp(['host'], w, { BP_HOST: bad });
      assert.equal(r.status, 1, bad);
      assert.match(r.stderr, /browser host/);
      assert.ok(!existsSync(w.log), `ssh ran for ${JSON.stringify(bad)}`);
    }
  } finally { cleanup(w); }
});

test('bp host prints the facts of a host that is ready, and closes the connection it opened', () => {
  const w = world();
  try {
    atDesktop(w); fakeBuild(w.remoteHome, 9999); fakeBuild(w.remoteHome, 1200);
    const r = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(r.status, 0, r.stderr);
    assert.deepEqual(r.stdout.trim().split('\n'), ['host air', `user ${me}`, 'desktop yes', 'chromium chromium-9999 chromium-1200', `port ${w.port} free`, 'ok']);
    const master = sshCalls(w).find((c) => c.argv.includes('-fN'));
    for (const o of ['ControlMaster=yes', `ControlPath=/tmp/bp-ssh-${w.port}.sock`, 'ControlPersist=yes', 'ServerAliveInterval=15', 'ServerAliveCountMax=3', 'BatchMode=yes']) assert.ok(master.argv.includes(o), `the shared connection was opened without ${o}`);
    assert.ok(!existsSync(`/tmp/bp-ssh-${w.port}.sock`), 'bp host left the connection it opened');
    // Without BP_PORT there is no port to report on.
    const noPort = rbp(['host'], w, { BP_HOST: 'air', BP_PORT: undefined });
    assert.equal(noPort.status, 0, noPort.stderr);
    assert.doesNotMatch(noPort.stdout, /^port /m);
    assert.equal(lastLine(noPort.stdout), 'ok');
  } finally { cleanup(w); }
});

test('bp host keeps a connection that was already open', () => {
  const w = world();
  try {
    atDesktop(w); fakeBuild(w.remoteHome, 9999);
    writeFileSync(`/tmp/bp-ssh-${w.port}.sock`, 'a session of this port');
    const r = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(r.status, 0, r.stderr);
    assert.ok(!sshCalls(w).some((c) => c.argv.includes('-fN') || c.argv.includes('exit')), 'bp host opened or closed a connection a session holds');
    assert.ok(existsSync(`/tmp/bp-ssh-${w.port}.sock`));
  } finally { cleanup(w); }
});

test('a Tailscale approval request ends bp host with exit 3 and the link', async () => {
  const w = world();
  try {
    const start = Date.now();
    const r = rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check' });
    assert.ok(Date.now() - start < 5000, `bp host took ${Date.now() - start} ms`);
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
  const w = world(); let waiting = [];
  try {
    const r = rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'check', BP_APPROVAL_WAIT: '30' });
    assert.equal(r.status, 3, r.stderr);
    for (let i = 0; i < 50 && !waiting.length; i++) { await sleep(100); waiting = sshCalls(w).filter((c) => c.argv.includes('ServerAliveInterval=0')); }
    assert.equal(waiting.length, 1, 'no background connection is waiting for the approval');
    assert.ok(alive(waiting[0].pid), 'the background connection is not running');
    assert.ok(waiting[0].argv.includes('air') && waiting[0].argv.at(-1) === 'true');
    assert.ok(!waiting[0].argv.some((a) => a.startsWith('ControlPath=')), 'the waiting connection must not take the shared connection\'s place');
    const first = sshCalls(w).find((c) => c.argv.includes('-fN'));
    assert.ok(!alive(first.pid), 'the attempt that met the approval request is still running');
  } finally {
    for (const c of waiting) try { process.kill(c.pid, 'SIGTERM'); } catch {}
    cleanup(w);
  }
});

test('the background approval connection ends by itself after BP_APPROVAL_WAIT seconds', async () => {
  const w = world(); let waiting = [];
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

test('a host that does not answer ends with exit 4 and tells the agent to ask', () => {
  const w = world();
  try {
    const r = rbp(['host'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'down' });
    assert.equal(r.status, 4, r.stderr);
    assert.match(r.stderr, /browser host air is not reachable/);
    assert.match(r.stderr, /Operation timed out/);
    assert.match(r.stderr, /ask the product owner what to do; do not run headless or on this Mac unless they say so/);
    assert.equal(lastLine(r.stderr), 'reason: unreachable');
  } finally { cleanup(w); }
});

test('a host that never finishes logging in ends with exit 4 after BP_SSH_TIMEOUT', () => {
  const w = world();
  try {
    // An ssh that says nothing and never returns, like one stuck on a route that drops packets.
    const hang = path.join(w.bin, 'hang-ssh'); const pids = path.join(w.dir, 'hang.pids');
    writeFileSync(hang, `#!/bin/sh\ncase "$*" in *"-O check"*) exit 255;; esac\necho $$ >> "${pids}"\nexec sleep 30\n`); chmodSync(hang, 0o755);
    const start = Date.now();
    const r = rbp(['host'], w, { BP_HOST: 'air', BP_SSH: hang });
    assert.ok(Date.now() - start < 5000, `bp host took ${Date.now() - start} ms`);
    assert.equal(r.status, 4, r.stderr);
    assert.match(r.stderr, /browser host air is not reachable/);
    assert.equal(lastLine(r.stderr), 'reason: unreachable');
    const hung = readFileSync(pids, 'utf8').trim().split('\n').map(Number);
    assert.equal(hung.length, 1);
    assert.ok(!alive(hung[0]), 'the hung ssh was left running');
  } finally { cleanup(w); }
});

test('a host where the ssh user is not at the desktop, or with no Chromium, ends with exit 4 and the fix', () => {
  const w = world();
  try {
    fakeBuild(w.remoteHome, 9999);
    stub(w, 'stat', 'echo root');
    const desk = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(desk.status, 4, desk.stderr);
    assert.match(desk.stderr, /log in at the browser host as/);
    assert.equal(lastLine(desk.stderr), 'reason: no-desktop');
    assert.ok(!existsSync(`/tmp/bp-ssh-${w.port}.sock`), 'a failed check left the connection it opened');

    atDesktop(w); rmSync(path.join(w.remoteHome, 'Library'), { recursive: true });
    const none = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(none.status, 4, none.stderr);
    assert.match(none.stderr, /no Playwright Chromium/);
    assert.match(none.stderr, /bp host --install/);
    assert.equal(lastLine(none.stderr), 'reason: no-chromium');
    // A build for another arch does not count.
    const other = fakeBuild(w.remoteHome, 9999).replace(`chrome-mac-${ARCH}`, `chrome-mac-${ARCH === 'arm64' ? 'x64' : 'arm64'}`);
    rmSync(path.join(w.remoteHome, `Library/Caches/ms-playwright/chromium-9999/chrome-mac-${ARCH}`), { recursive: true });
    mkdirSync(path.dirname(other), { recursive: true }); writeFileSync(other, '#!/bin/sh\n'); chmodSync(other, 0o755);
    assert.equal(lastLine(rbp(['host'], w, { BP_HOST: 'air' }).stderr), 'reason: no-chromium');
  } finally { cleanup(w); }
});

test('help lists host and BP_HOST', () => {
  const w = world();
  try {
    const r = rbp(['help'], w);
    assert.match(r.stdout, /^ {2}host\b/m);
    assert.match(r.stdout, /BP_HOST/);
  } finally { cleanup(w); }
});
