import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, chmodSync, existsSync, rmSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';
import { requireSeal } from '../fixtures/sealed.mjs';

// No test in this file ends a process: not the test, not a stand-in, not bp while it is under test. Whatever a test starts ends by
// itself (a bp that hangs is ended by the helper's own 30 s limit, the one exception). `bp kill`, a launch on the fake host, a time limit that makes bp end its ssh, an approval that leaves a connection waiting:
// none of that is tested here; it is checked by hand on the real machines. Do not add such a test.
// On top of that the run is sealed: it refuses to start unless the operating system keeps its signals in (see fixtures/sealed.mjs).
requireSeal();

const BP = path.resolve(import.meta.dirname, '../bin/bp.mjs');
const FAKE_SSH = path.resolve(import.meta.dirname, '../fixtures/fake-ssh.mjs');
const FAKE_CHROMIUM = path.resolve(import.meta.dirname, '../fixtures/fake-chromium.mjs');
const ARCH = process.arch === 'arm64' ? 'arm64' : 'x64';

// A working Mac and a browser host, both in one temp directory: HOME is the working Mac's, FAKE_SSH_HOME the host's, and BP_TMP, where bp
// keeps what it names by port on either Mac (/tmp outside the tests), is the directory itself. So no two tests, and no two runs of the
// suite side by side, share a path, and a test removes nothing it did not create. The directory's name is short, since a control socket
// lives in it and a unix socket path may be 104 characters at most. The port is one the OS just gave out, as in bp.test.mjs.
const freePort = () => new Promise((resolve) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(String(port))); }); });
const world = async () => {
  const dir = mkdtempSync('/tmp/bpt-');
  const w = { dir, home: path.join(dir, 'mac'), remoteHome: path.join(dir, 'host'), bin: path.join(dir, 'stubs'), log: path.join(dir, 'ssh.log'), port: await freePort() };
  for (const d of [w.home, w.remoteHome, w.bin]) mkdirSync(d);
  return w;
};
// The working Mac's id as bp writes it into names on the browser host: the tests set it (BP_MAC_ID), so none needs ioreg.
const MAC = 'test-mac';
const sock = (w) => `${w.dir}/bp-ssh-${w.port}.sock`;
// No test in this file starts a process that outlives its own command, and none sends a signal: what a test leaves is its directory.
const cleanup = (w) => rmSync(w.dir, { recursive: true, force: true });
// bp with the fake ssh; BP_HOST and COMPOSE_CONFIG are cleared so the developer's own setting never reaches a test. Every call of the
// fake ssh is a Node start, which takes seconds on a loaded machine, so ssh gets 10 s here; a test of the time limit sets a short one.
const bpEnv = (w, env) => ({ ...process.env, BP_HOST: undefined, COMPOSE_CONFIG: undefined, BP_HEADLESS: undefined, BP_CHROME: undefined, BP_PROFILE: undefined, BP_EXT: undefined, BP_HOST_TIMEOUT: undefined,
  BP_PORT: w.port, BP_TMP: w.dir, BP_MAC_ID: MAC, BP_SSH: FAKE_SSH, BP_SSH_TIMEOUT: '10000', BP_APPROVAL_WAIT: '0',
  HOME: w.home, FAKE_SSH_HOME: w.remoteHome, FAKE_SSH_LOG: w.log, FAKE_SSH_PATH: w.bin, ...env });
// When this helper's own limit ends bp, the result says so in stderr, which every assertion prints, so it does not read as a wrong status.
const rbp = (args, w, env = {}) => {
  const r = spawnSync(process.execPath, [BP, ...args], { cwd: w.dir, encoding: 'utf8', timeout: 30000, env: bpEnv(w, env) });
  if (r.error || r.signal) r.stderr = `${r.stderr || ''}\n[the test helper ended bp ${args.join(' ')}: signal ${r.signal}, ${r.error?.message || 'no error'}]`;
  return r;
};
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
const stub = (w, name, script) => { const f = path.join(w.bin, name); writeFileSync(f, `#!/bin/sh\n${script}\n`); chmodSync(f, 0o755); };
// The desktop belongs to the ssh user, whoever sits at this machine's console.
const atDesktop = (w) => stub(w, 'stat', 'id -un');
const me = spawnSync('id', ['-un'], { encoding: 'utf8' }).stdout.trim();
// caffeinate on the browser host: this one drops its flags and becomes the command, so no test keeps this Mac awake.
const ready = (w) => { atDesktop(w); stub(w, 'caffeinate', 'while [ "${1#-}" != "$1" ]; do shift; done\nexec "$@"'); };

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


test('remote() keeps its 30 s limit when a caller passes timeout: undefined', async () => {
  const code = `const seen = []; const o = globalThis.setTimeout; globalThis.setTimeout = (f, ms, ...a) => { seen.push(ms); return o(f, ms, ...a); };
const m = await import(${JSON.stringify(path.resolve(import.meta.dirname, '../bin/remote.mjs'))});
await m.remote('air', '1', 'true', { timeout: undefined }); console.log(JSON.stringify(seen));`;
  const r = spawnSync(process.execPath, ['--input-type=module', '-e', code], { encoding: 'utf8', env: { ...process.env, BP_SSH: '/usr/bin/true' } });
  assert.equal(r.status, 0, r.stderr);
  assert.ok(JSON.parse(r.stdout).includes(30000), `no 30 s timer was set: ${r.stdout}`);
});


test('an absolute --profile the browser host cannot make is refused by name, and one it can make is not', async () => {
  const w = await world();
  try {
    const locked = path.join(w.remoteHome, 'locked'); mkdirSync(locked); chmodSync(locked, 0o555);
    const file = path.join(w.remoteHome, 'file'); writeFileSync(file, '');
    const code = `const m = await import(${JSON.stringify(path.resolve(import.meta.dirname, '../bin/remote.mjs'))});
for (const p of JSON.parse(process.argv[1])) console.log(await m.needProfile('air', ${JSON.stringify(w.port)}, p).then(() => 'ok', (e) => e.message));`;
    const ask = [`${locked}/me/it's a profile`, `${file}/p`, `${w.remoteHome}/new/p`, w.remoteHome, '~/p'];
    const r = spawnSync(process.execPath, ['--input-type=module', '-e', code, JSON.stringify(ask)], { encoding: 'utf8', timeout: 30000, env: bpEnv(w, {}) });
    assert.equal(r.status, 0, r.stderr);
    const [inLocked, inFile, ...fine] = r.stdout.trim().split('\n');
    assert.ok(inLocked.includes("it's a profile") && inLocked.includes('browser host air') && inLocked.includes(`${locked} is not`), inLocked);
    assert.ok(inFile.includes(`${file} is not`), inFile);
    assert.deepEqual(fine, ['ok', 'ok', 'ok']);
  } finally { chmodSync(path.join(w.remoteHome, 'locked'), 0o755); cleanup(w); }
});


// A pid that is certainly gone: a command that has already finished.
const deadPid = () => spawnSync(process.execPath, ['-e', '0']).pid;
const lockOf = (w) => `${w.dir}/bp-lock-${w.port}`;

test('a bp command waits for the command that holds the port\'s lock, and opens no connection while it waits', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999);
    writeFileSync(lockOf(w), String(process.pid));  // this test's own process: alive, and not one bp may take over
    const r = rbp(['host'], w, { BP_HOST: 'air', BP_LOCK_WAIT: '400' });
    assert.equal(r.status, 4, r.stderr);
    assert.match(r.stderr, new RegExp(`another bp command \\(pid ${process.pid}\\)`));
    assert.ok(!sshCalls(w).some((c) => c.argv.includes('-fN')), 'a connection was opened beside the one the lock holder is working on');
    assert.equal(readFileSync(lockOf(w), 'utf8'), String(process.pid), 'bp took a lock that was not its own');
  } finally { cleanup(w); }
});

test('a lock whose command is gone is taken over, and released when the command ends', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999);
    writeFileSync(lockOf(w), String(deadPid()));
    const r = rbp(['host'], w, { BP_HOST: 'air' });
    assert.equal(r.status, 0, r.stderr);
    assert.ok(!existsSync(lockOf(w)), 'bp left its lock behind');
  } finally { cleanup(w); }
});

test('a lost connection is not reopened while another command holds the port\'s lock: its connection is left alone', async () => {
  const w = await world();
  try {
    atDesktop(w);
    const dir = `${w.dir}/bp-session-${MAC}-${w.port}`;
    writeFileSync(`${w.dir}/bp-remote-${w.port}.json`, JSON.stringify({ host: 'air', port: Number(w.port), control: sock(w), socks: 50123, dir, profile: `${w.dir}/p`, pid: 1 }) + '\n');
    writeFileSync(sock(w), 'the connection a launch is building');
    writeFileSync(lockOf(w), String(process.pid));
    // No browser answers on this port, as when it was just closed: bp list would reopen the connection, which a launch in the middle owns.
    const r = rbp(['list'], w, { BP_HOST: 'air', BP_LOCK_WAIT: '400' });
    assert.equal(r.status, 4, r.stderr);
    assert.ok(!sshCalls(w).some((c) => c.argv.includes('exit') || c.argv.includes('-fN')), 'bp ended or opened a connection it did not own');
    assert.ok(existsSync(sock(w)), 'the other command\'s connection is gone');
  } finally { cleanup(w); }
});

// ps and kill as stubs on PATH: ps lists made-up processes, kill only writes what it was asked to a file. No process is ended.
test('strays of a port are ended: every master of its control path but the one holding the socket, and all of them when the connection is ending', async () => {
  const w = await world();
  const stubs = path.join(w.dir, 'stubs2'); mkdirSync(stubs);
  const killed = path.join(w.dir, 'killed');
  const m = (port, pid) => `${pid} ssh -fN -o ControlMaster=yes -o ControlPath=${w.dir}/bp-ssh-${port}.sock -o ControlPersist=yes air`;
  const lines = [m(w.port, 111), m(w.port, 222), m(Number(w.port) + 1, 333), `444 ssh -o ControlPath=${sock(w)} air true`, `555 vim ${sock(w)} -fN ControlMaster=yes`, m(w.port, 666)];
  writeFileSync(path.join(stubs, 'ps'), `#!/bin/sh\ncat <<'EOF2'\n${lines.join('\n')}\nEOF2\n`); chmodSync(path.join(stubs, 'ps'), 0o755);
  writeFileSync(path.join(stubs, 'kill'), `#!/bin/sh\necho "$@" >> '${killed}'\n`); chmodSync(path.join(stubs, 'kill'), 0o755);
  const saved = { ...process.env };
  Object.assign(process.env, { PATH: `${stubs}:${process.env.PATH}`, BP_TMP: w.dir, BP_SSH: FAKE_SSH, BP_SSH_TIMEOUT: '10000', FAKE_SSH_HOME: w.remoteHome, FAKE_SSH_LOG: w.log, FAKE_SSH_MASTER_PID: '222' });
  try {
    const { endStrays } = await import('../bin/remote.mjs');
    writeFileSync(sock(w), 'the master that holds the socket');
    assert.deepEqual(await endStrays('air', w.port), [111, 666]);  // 222 holds the socket; 333 is another port, 444 is no master, 555 no ssh
    assert.deepEqual(readFileSync(killed, 'utf8').trim().split('\n'), ['-TERM 111', '-TERM 666']);
    rmSync(killed);
    assert.deepEqual(await endStrays('air', w.port, { all: true }), [111, 222, 666]);
    rmSync(killed); rmSync(sock(w));
    // No master holds the socket: every master of the path is a stray.
    assert.deepEqual(await endStrays('air', w.port), [111, 222, 666]);
  } finally { for (const k of Object.keys(process.env)) if (!(k in saved)) delete process.env[k]; Object.assign(process.env, saved); cleanup(w); }
});

const config = (w, doc) => { mkdirSync(path.join(w.home, '.compose'), { recursive: true }); writeFileSync(path.join(w.home, '.compose/config.json'), JSON.stringify(doc)); };

test('the active workspace\'s browser_host beats the top level\'s, and BP_HOST beats both', async () => {
  const w = await world();
  try {
    atDesktop(w); hostBuild(w, 9999);
    config(w, { browser_host: 'air', workspace: 'work', workspaces: { work: { browser_host: 'studio' }, play: { browser_host: 'mini' } } });
    rbp(['host'], w);
    assert.ok(sshCalls(w).length && sshCalls(w).every((c) => c.argv.includes('studio') && !c.argv.includes('air')), 'the workspace host was not used');
    rmSync(w.log);
    rbp(['host'], w, { BP_HOST: 'pro' });
    assert.ok(sshCalls(w).every((c) => c.argv.includes('pro')), 'BP_HOST did not win');
    rmSync(w.log);
    config(w, { browser_host: 'air', workspace: 'work', workspaces: { work: {} } });  // a workspace that sets none leaves the top level's
    rbp(['host'], w);
    assert.ok(sshCalls(w).length && sshCalls(w).every((c) => c.argv.includes('air')), 'the top level host was not used');
    rmSync(w.log);
    config(w, { browser_host: 'air', workspace: 'work', workspaces: { work: { browser_host: null } } });  // null at a level is none
    const none = rbp(['host'], w);
    assert.match(none.stdout, /no browser host/);
  } finally { cleanup(w); }
});

test('local_runs deny with no browser host refuses every launch, headless too, and starts nothing here', async () => {
  const w = await world();
  try {
    const marker = path.join(w.dir, 'launched'); const chrome = path.join(w.dir, 'chrome');
    writeFileSync(chrome, `#!/bin/sh\ntouch ${marker}\n`); chmodSync(chrome, 0o755);
    for (const [args, env] of [[['launch', 'about:blank'], {}], [['launch', '--headless', 'about:blank'], {}], [['launch', 'about:blank'], { BP_HEADLESS: '1' }]]) {
      const r = rbp(args, w, { BP_LOCAL_RUNS: 'deny', BP_CHROME: chrome, ...env });
      assert.equal(r.status, 4, r.stderr);
      assert.match(r.stderr, /local_runs is deny.*no browser host is set/);
      assert.equal(lastLine(r.stderr), 'reason: local-denied');
    }
    config(w, { workspace: 'work', workspaces: { work: { local_runs: 'deny' } } });  // from the config's workspace the same
    const r = rbp(['launch', '--headless'], w, { BP_CHROME: chrome });
    assert.equal(r.status, 4, r.stderr);
    assert.equal(lastLine(r.stderr), 'reason: local-denied');
    assert.ok(!existsSync(marker), 'a browser started on this Mac although local_runs is deny');
    const bad = rbp(['launch'], w, { BP_LOCAL_RUNS: 'maybe', BP_CHROME: chrome });
    assert.equal(bad.status, 1, bad.stderr);
    assert.match(bad.stderr, /neither allow nor deny/);
  } finally { cleanup(w); }
});

test('local_runs deny with a host that does not answer waits on it, says so, and never falls back to this Mac', async () => {
  const w = await world();
  try {
    const marker = path.join(w.dir, 'launched'); const chrome = path.join(w.dir, 'chrome');
    writeFileSync(chrome, `#!/bin/sh\ntouch ${marker}\n`); chmodSync(chrome, 0o755);
    const env = { BP_LOCAL_RUNS: 'deny', BP_HOST: 'air', FAKE_SSH_MODE: 'down', BP_CHROME: chrome };
    const waited = rbp(['launch', '--headless'], w, { ...env, BP_HOST_WAIT: '2', BP_HOST_POLL: '300' });
    assert.equal(waited.status, 4, waited.stderr);
    assert.ok((waited.stderr.match(/bp: waiting on air/g) || []).length >= 1, waited.stderr);
    assert.match(waited.stderr, /waiting on air: it still does not answer/);
    assert.match(waited.stderr, /nothing runs on this Mac/);
    assert.equal(lastLine(waited.stderr), 'reason: waiting');
    assert.ok(sshCalls(w).length, 'a headless launch with local_runs deny never went to the host');
    // With local runs allowed a down host is the plain exit 4, with no waiting, and a headless launch stays on this Mac.
    const plain = rbp(['launch', 'about:blank'], w, { BP_HOST: 'air', FAKE_SSH_MODE: 'down', BP_CHROME: chrome });
    assert.equal(plain.status, 4, plain.stderr);
    assert.doesNotMatch(plain.stderr, /waiting on air/);
    assert.equal(lastLine(plain.stderr), 'reason: unreachable');
    assert.ok(!existsSync(marker), 'a browser started on this Mac');
  } finally { cleanup(w); }
});
