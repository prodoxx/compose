import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, chmodSync, existsSync, rmSync, readdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { createServer } from 'node:http';
import path from 'node:path';
import { requireSeal } from '../fixtures/sealed.mjs';

// No test here runs unless the operating system keeps this run's signals in (see fixtures/sealed.mjs).
requireSeal();

const BP = path.resolve(import.meta.dirname, '../bin/bp.mjs');
const pw = `${process.env.HOME}/Library/Caches/ms-playwright`;
const v = existsSync(pw) && readdirSync(pw).filter((d) => /^chromium-\d+$/.test(d)).sort((a, b) => b.slice(9) - a.slice(9))[0];
const CHROME = process.env.BP_CHROME || `${pw}/${v}/chrome-mac-${process.arch === 'arm64' ? 'arm64' : 'x64'}/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing`;
// A test that starts Chromium itself passes what `bp launch` passes, so no test run puts a Keychain dialog on the screen either, and
// --no-sandbox: the tests run inside a sandbox already (fixtures/sealed.mjs), and Chromium cannot open its own inside another.
const NO_KEYCHAIN = ['--use-mock-keychain', '--password-store=basic', '--no-sandbox'];
// What every bp of this file runs with: no browser host, whatever the developer's shell or config says (an empty BP_HOST is read before
// config.json), and a directory of this file's own for what bp keeps by port (BP_TMP, /tmp outside the tests), so a session file someone
// left in /tmp for a port the OS hands out here never reaches a test.
const TMP = mkdtempSync('/tmp/bpt-'); after(() => rmSync(TMP, { recursive: true, force: true }));
const base = () => ({ ...process.env, BP_HOST: '', BP_TMP: TMP });
const bp = (args, env = {}, cwd = tmpdir()) => spawnSync(process.execPath, [BP, ...args], { cwd, encoding: 'utf8', env: { ...base(), ...env } });
const freePort = () => new Promise((resolve) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(String(port))); }); });
// Chrome writes its profile while it shuts down, so the profile is removed only once it has exited (SIGKILL after `grace` ms).
const stopChrome = async (chrome, profile, grace = 5000) => {
  if (chrome.exitCode === null && chrome.signalCode === null) {
    const exited = new Promise((r) => chrome.once('exit', r));
    chrome.kill();
    const timer = setTimeout(() => chrome.kill('SIGKILL'), grace);
    await exited; clearTimeout(timer);
  }
  rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });  // helper processes may still write into it for a moment after the browser exits
};

test('stopChrome removes the profile only after the browser exits, and SIGKILLs one that ignores SIGTERM', async () => {
  // Stand-ins for Chrome: one writes into its profile when told to stop, the other ignores SIGTERM.
  for (const [trap, grace, status] of [['touch "$0/Preferences"; exit 0', 10000, [0, null]], ['', 500, [null, 'SIGKILL']]]) {
    const profile = mkdtempSync(path.join(tmpdir(), 'bp-stop-'));
    const chrome = spawn('/bin/sh', ['-c', `trap '${trap}' TERM; touch "$0/ready"; while :; do sleep 0.05; done`, profile], { stdio: 'ignore' });
    while (!existsSync(path.join(profile, 'ready'))) await new Promise((r) => setTimeout(r, 20));
    await stopChrome(chrome, profile, grace);
    assert.deepEqual([chrome.exitCode, chrome.signalCode], status);
    assert.ok(!existsSync(profile), 'the profile was left behind');
  }
});

test('bp has no default port, and launch refuses a port that already has a browser or a bad viewport', async () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-port-'));
  const marker = path.join(dir, 'launched');
  const chrome = path.join(dir, 'fake-chrome');
  writeFileSync(chrome, `#!/bin/sh\ntouch "${marker}"\n`); chmodSync(chrome, 0o755);
  const noPort = bp(['list'], { BP_PORT: undefined }, dir);
  assert.equal(noPort.status, 1);
  assert.match(noPort.stderr, /set BP_PORT/);
  // A stand-in for the product owner's browser answers on the port.
  const server = createServer((_, res) => res.end('{}')); await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const taken = await new Promise((r) => spawn(process.execPath, [BP, 'launch'], { env: { ...base(), BP_PORT: String(server.address().port), BP_CHROME: chrome } }).on('exit', r));
  server.close();
  assert.equal(taken, 1);
  // A port the OS just gave out: a fixed number in the range it hands out could be another test's browser.
  const bad = bp(['launch', '--viewport', '390'], { BP_PORT: await freePort(), BP_CHROME: chrome }, dir);
  assert.match(bad.stderr, /WIDTHxHEIGHT/);
  assert.ok(!existsSync(marker), 'launch started a browser anyway');
  rmSync(dir, { recursive: true, force: true });
});

test('--help and -h print usage and exit 0 without running any command', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-help-'));
  const marker = path.join(dir, 'launched');
  const chrome = path.join(dir, 'fake-chrome');
  writeFileSync(chrome, `#!/bin/sh\ntouch "${marker}"\n`); chmodSync(chrome, 0o755);
  // An unused port, a stub browser and a missing jev dir: nothing real can be touched even if a command runs.
  const env = { BP_PORT: '59871', BP_CHROME: chrome, JEV_DIR: path.join(dir, 'no-jev') };
  const cmds = ['launch', 'list', 'open', 'snap', 'hosts', 'text', 'click', 'clicktext', 'type', 'key', 'scroll', 'eval', 'upload', 'shot', 'reload', 'form', 'cookies', 'record', 'close', 'goal', 'kill', 'help'];
  for (const argv of [['--help'], ['-h'], ...cmds.flatMap((c) => [[c, '--help'], [c, '-h'], [c, 'x', '--help']])]) {
    const r = bp(argv, env, dir);
    assert.equal(r.status, 0, `bp ${argv.join(' ')} exited ${r.status}: ${r.stderr}`);
    assert.match(r.stdout, /launch \[url\]/, `bp ${argv.join(' ')} did not print usage`);
    assert.doesNotMatch(r.stdout, /up on :|killed|jev →|recording/, `bp ${argv.join(' ')} ran the command`);
  }
  assert.ok(!existsSync(marker), 'a --help invocation launched the browser');
  assert.ok(!existsSync(path.join(dir, '-h')) && !existsSync(path.join(dir, 'x')), 'record created a directory');
  rmSync(dir, { recursive: true, force: true });
});

test('type focuses the --selector element, even inside a shadow root, before typing', { skip: !existsSync(CHROME) && 'Playwright Chromium not installed' }, async (t) => {
  const profile = mkdtempSync(path.join(tmpdir(), 'bp-type-'));
  // Port 0: Chrome listens on a free port and writes it to DevToolsActivePort, so runs that overlap never share a browser.
  const chrome = spawn(CHROME, ['--headless=new', `--user-data-dir=${profile}`, '--no-first-run', ...NO_KEYCHAIN, '--remote-debugging-port=0', 'about:blank'], { stdio: 'ignore' });
  t.after(() => stopChrome(chrome, profile));
  const portFile = path.join(profile, 'DevToolsActivePort'); let port;
  for (let i = 0; i < 40 && !port; i++) { await new Promise((r) => setTimeout(r, 250)); port = existsSync(portFile) && readFileSync(portFile, 'utf8').match(/^\d+/)?.[0]; }
  assert.ok(port, 'Chrome wrote no DevToolsActivePort');
  const env = { BP_PORT: port };
  // Focus starts on another input, so typing without focusing the target lands in the wrong field.
  const html = `<title>typetest</title><input id=other autofocus><div id=host></div><script>document.getElementById('host').attachShadow({mode:'open'}).innerHTML='<textarea></textarea>'</script>`;
  assert.equal(bp(['open', 'data:text/html,' + encodeURIComponent(html), '--wait', '1000'], env).status, 0);
  const r = bp(['type', 'typetest', 'hello', '--selector', 'textarea'], env);
  assert.equal(r.status, 0, r.stderr);
  const v = bp(['eval', 'typetest', `JSON.stringify([document.getElementById('host').shadowRoot.querySelector('textarea').value, document.getElementById('other').value])`], env);
  assert.equal(v.stdout.trim(), '["hello",""]');
  const missing = bp(['type', 'typetest', 'x', '--selector', '#nope'], env);
  assert.equal(missing.status, 1);
  assert.match(missing.stderr, /no element matching "#nope"/);
});

// goal's environment: a fake uv on PATH records the env it gets; HOME (or COMPOSE_CONFIG) points at temp config.json and auth.json.
const KEYS = ['TYPESAFE_API_KEY', 'OPENROUTER_API_KEY', 'TEXT_MODEL_API_KEY'];
const goalEnv = (files, extra = {}) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-goal-'));
  const out = path.join(dir, 'env.txt');
  mkdirSync(path.join(dir, 'bin'));
  writeFileSync(path.join(dir, 'bin', 'uv'), `#!/bin/sh\nenv > "${out}"\n`); chmodSync(path.join(dir, 'bin', 'uv'), 0o755);
  for (const [f, v] of Object.entries(files)) { mkdirSync(path.dirname(path.join(dir, f)), { recursive: true }); writeFileSync(path.join(dir, f), JSON.stringify(v)); }
  const env = { HOME: dir, PATH: `${dir}/bin:${process.env.PATH}`, BP_PORT: '59873', JEV_DIR: dir, COMPOSE_CONFIG: undefined, ...Object.fromEntries(KEYS.map((k) => [k, undefined])) };
  for (const [k, v] of Object.entries(extra)) env[k] = v.replace('$DIR', dir);
  const r = bp(['goal', 'about:blank', 'stop'], env, dir);
  assert.equal(r.status, 0, r.stderr);
  for (const k of ['sk-or-', 'ts-']) assert.ok(!r.stdout.includes(k) && !r.stderr.includes(k), 'goal printed a key');
  const seen = Object.fromEntries(readFileSync(out, 'utf8').split('\n').filter((l) => l.includes('=')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1)]));
  rmSync(dir, { recursive: true, force: true });
  return Object.fromEntries(KEYS.filter((k) => k in seen).map((k) => [k, seen[k]]));
};
const auth = { typesafe: 'ts-test', workspaces: { default: { openrouter: 'sk-or-default' }, acme: { openrouter: 'sk-or-acme' }, bare: { linear: 'lin-x' } } };
const all = (or) => ({ TYPESAFE_API_KEY: 'ts-test', OPENROUTER_API_KEY: or, TEXT_MODEL_API_KEY: or });

test('goal gives the uv child the active workspace keys from auth.json', () => {
  assert.deepEqual(goalEnv({ '.compose/config.json': { workspace: 'acme' }, '.compose/auth.json': auth }), all('sk-or-acme'));
});

test("goal falls back to default's OpenRouter key, and to the default workspace when config.json names none", () => {
  assert.deepEqual(goalEnv({ '.compose/config.json': { workspace: 'bare' }, '.compose/auth.json': auth }), all('sk-or-default'));
  assert.deepEqual(goalEnv({ '.compose/config.json': {}, '.compose/auth.json': auth }), all('sk-or-default'));
});

test('goal adds none of the keys without auth.json or without config.json', () => {
  assert.deepEqual(goalEnv({ '.compose/config.json': { workspace: 'acme' } }), {});
  assert.deepEqual(goalEnv({ '.compose/auth.json': auth }), {});
});

// goal's verdict: a fake uv on PATH records its env and argv and exits with $FAKE_UV_EXIT, as jev does (0 only when the goal is done).
const goalRun = (env = {}, extra = []) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-goal-'));
  mkdirSync(path.join(dir, 'bin'));
  writeFileSync(path.join(dir, 'bin', 'uv'), `#!/bin/sh\nenv > "${dir}/env.txt"\necho "$@" > "${dir}/argv.txt"\nexit \${FAKE_UV_EXIT:-0}\n`); chmodSync(path.join(dir, 'bin', 'uv'), 0o755);
  const r = bp(['goal', 'about:blank', 'stop', ...extra], { HOME: dir, PATH: `${dir}/bin:${process.env.PATH}`, BP_PORT: '59874', JEV_DIR: dir, BU_NAME: undefined, ...env }, dir);
  const seen = Object.fromEntries(readFileSync(path.join(dir, 'env.txt'), 'utf8').split('\n').filter((l) => l.includes('=')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1)]));
  const argv = readFileSync(path.join(dir, 'argv.txt'), 'utf8').trim();
  rmSync(dir, { recursive: true, force: true });
  return { status: r.status, seen, argv };
};

test('goal exits with jev\'s code: non-zero when jev fails or the goal ends blocked', () => {
  assert.equal(goalRun().status, 0);
  for (const code of ['1', '3']) assert.equal(goalRun({ FAKE_UV_EXIT: code }).status, Number(code));
  assert.match(goalRun().argv, /python -m jev_ultrafast --progress -- about:blank stop$/);  // the runner that exits 1 unless done
});

test('goal hands --secrets to jev as env var names, never values', () => {
  const { status, argv } = goalRun({ E2E_PASSWORD: 'pw-Sekr3t!' }, ['--secrets', '{"Password":"$E2E_PASSWORD"}']);
  assert.equal(status, 0);
  assert.match(argv, /--progress --secrets \{"Password":"\$E2E_PASSWORD"\} -- about:blank stop$/);
  assert.doesNotMatch(argv, /pw-Sekr3t!/);
});

test('goal keeps a BU_NAME the caller set, so the caller can end the daemon it starts', () => {
  assert.equal(goalRun({ BU_NAME: 'fc-e2e-5000' }).seen.BU_NAME, 'fc-e2e-5000');
  assert.equal(goalRun().seen.BU_NAME, 'bp59874');
});

test('goal fails when jev cannot even start', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-nojev-'));
  const r = bp(['goal', 'about:blank', 'say hi'], { JEV_DIR: dir, BP_PORT: '59875' }, dir);
  rmSync(dir, { recursive: true, force: true });
  assert.notEqual(r.status, 0, r.stdout + r.stderr);
});

test("goal reads config.json and auth.json from $COMPOSE_CONFIG's directory, not ~/.compose", () => {
  const decoy = { typesafe: 'ts-decoy', workspaces: { default: { openrouter: 'sk-or-decoy' } } };
  const files = { '.compose/config.json': {}, '.compose/auth.json': decoy, 'alt/config.json': { workspace: 'acme' }, 'alt/auth.json': auth };
  assert.deepEqual(goalEnv(files, { COMPOSE_CONFIG: '$DIR/alt/config.json' }), all('sk-or-acme'));
});

// A browser that comes up and answers everything but Page.captureScreenshot, as Chrome for Testing 149 on macOS did. bp/fixtures/fake-chromium.mjs
// stands in for it: `fakeBrowser` writes an executable that runs it, replying to screenshots (`ok`) or never (`hang`).
const FAKE = path.resolve(import.meta.dirname, '../fixtures/fake-chromium.mjs');
const fakeBrowser = (file, shot, product) => {
  mkdirSync(path.dirname(file), { recursive: true });
  writeFileSync(file, `#!/bin/sh\nFAKE_SHOT=${shot} FAKE_PRODUCT=${product} exec "${process.execPath}" "${FAKE}" "$@"\n`); chmodSync(file, 0o755);
};
const portAnswers = (port) => fetch(`http://127.0.0.1:${port}/json/version`).then(() => true, () => false);
// A pid bp printed is signalled only when that process is the fake browser, by its command line.
const isFake = (pid) => /fake-chromium\.mjs/.test(spawnSync('/bin/ps', ['-o', 'command=', '-p', String(pid)], { encoding: 'utf8' }).stdout);
const stopFake = async (port, out = '') => { const pid = Number(out.match(/pid (\d+)/)?.[1]); if (pid > 1 && isFake(pid)) try { process.kill(pid, 'SIGKILL'); } catch {} for (let i = 0; i < 40 && await portAnswers(port); i++) await new Promise((r) => setTimeout(r, 50)); };
const bpAsync = (args, env, cwd = tmpdir()) => new Promise((resolve) => {
  const c = spawn(process.execPath, [BP, ...args], { cwd, env: { ...base(), ...env } }); let stdout = '', stderr = '';
  c.stdout.on('data', (d) => { stdout += d; }); c.stderr.on('data', (d) => { stderr += d; }); c.on('exit', (status) => resolve({ status, stdout, stderr }));
});

test('shot stops with a message naming the browser when it never answers Page.captureScreenshot, and writes a png when it does', async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-shot-')); t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const [mode, product] of [['hang', 'FakeChrome/149'], ['ok', 'FakeChrome/157']]) {
    const port = await freePort(); const browser = path.join(dir, `chrome-${mode}`); fakeBrowser(browser, mode, product);
    const child = spawn(browser, [`--remote-debugging-port=${port}`], { stdio: 'ignore' }); t.after(() => child.kill('SIGKILL'));
    for (let i = 0; i < 40 && !await portAnswers(port); i++) await new Promise((r) => setTimeout(r, 50));
    const out = path.join(dir, `${mode}.png`); const started = Date.now();
    // 700 ms is enough to see a browser that never answers; one that does answer gets 2500, since bp itself takes that long to start on a loaded machine.
    const r = await bpAsync(['shot', 'about:blank', out], { BP_PORT: port, BP_SHOT_TIMEOUT: mode === 'hang' ? '700' : '2500' });
    if (mode === 'hang') {
      assert.equal(r.status, 1, r.stdout);
      assert.match(r.stderr, /FakeChrome\/149 never answered Page\.captureScreenshot in 0\.7s, so it cannot take screenshots/);
      assert.match(r.stderr, /BP_CHROME=<path>/);
      assert.ok(!existsSync(out) && Date.now() - started < 10000);
    } else {
      assert.equal(r.status, 0, r.stderr);
      assert.equal(readFileSync(out).subarray(1, 4).toString(), 'PNG');
    }
  }
});

test('launch does not report up for a browser that cannot take a screenshot, and stops it', async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-nosnap-')); t.after(() => rmSync(dir, { recursive: true, force: true }));
  const port = await freePort(); const browser = path.join(dir, 'chrome'); fakeBrowser(browser, 'hang', 'FakeChrome/149');
  const r = await bpAsync(['launch', '--headless', '--profile', path.join(dir, 'profile')], { BP_PORT: port, BP_CHROME: browser, BP_SHOT_TIMEOUT: '700', HOME: dir });
  t.after(() => stopFake(port, r.stdout));
  assert.equal(r.status, 1);
  assert.doesNotMatch(r.stdout, /up on/);
  assert.match(r.stderr, /no Chromium came up able to take a screenshot/);
  assert.ok(r.stderr.includes(`${browser}: FakeChrome/149 never answered Page.captureScreenshot`), r.stderr);
  assert.equal(await portAnswers(port), false, 'the browser that cannot take a screenshot was left running');
});

test('launch falls back to the next Playwright build when the newest cannot take a screenshot', async (t) => {
  const home = mkdtempSync(path.join(tmpdir(), 'bp-fallback-')); t.after(() => rmSync(home, { recursive: true, force: true }));
  const build = (n) => path.join(home, 'Library/Caches/ms-playwright', `chromium-${n}`, `chrome-mac-${process.arch === 'arm64' ? 'arm64' : 'x64'}`, 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing');
  fakeBrowser(build(1300), 'hang', 'FakeChrome/160'); fakeBrowser(build(1248), 'ok', 'FakeChrome/156'); fakeBrowser(build(1228), 'hang', 'FakeChrome/149');
  const port = await freePort();
  const r = await bpAsync(['launch', '--profile', path.join(home, 'profile')], { BP_PORT: port, BP_CHROME: undefined, BP_SHOT_TIMEOUT: '2500', HOME: home });
  t.after(() => stopFake(port, r.stdout));
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /up on :\d+ pid \d+ profile .* browser FakeChrome\/156/);
  assert.match(r.stderr, /chromium-1300.*FakeChrome\/160 never answered Page\.captureScreenshot.*trying the next Chromium/s);
  const s = await bpAsync(['shot', 'about:blank', path.join(home, 'a.png')], { BP_PORT: port, BP_SHOT_TIMEOUT: '2500' });
  assert.equal(s.status, 0, s.stderr);
});

test('launch on a reused profile checks the tab it opened, not a restored tab listed first that cannot be captured yet', async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-reuse-')); t.after(() => rmSync(dir, { recursive: true, force: true }));
  const port = await freePort(); const browser = path.join(dir, 'chrome'); fakeBrowser(browser, 'ok', 'FakeChrome/157');
  const r = await bpAsync(['launch', 'http://app.test:3000', '--profile', path.join(dir, 'profile')], { BP_PORT: port, BP_CHROME: browser, BP_SHOT_TIMEOUT: '3000', FAKE_RESTORED: '3', HOME: dir });
  t.after(() => stopFake(port, r.stdout));
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /up on :\d+ pid \d+ profile .* browser FakeChrome\/157/);
});

test('launch retries a capture that fails while the tab is loading, and says what failed only when the wait is over', async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-warm-')); t.after(() => rmSync(dir, { recursive: true, force: true }));
  const browser = path.join(dir, 'chrome'); fakeBrowser(browser, 'ok', 'FakeChrome/157');
  // Every capture fails with -32603 for the first 1.2s: launch waits it out and comes up.
  const port1 = await freePort();
  const r1 = await bpAsync(['launch', '--profile', path.join(dir, 'p1')], { BP_PORT: port1, BP_CHROME: browser, BP_SHOT_TIMEOUT: '5000', FAKE_WARMUP: '1200', HOME: dir });
  t.after(() => stopFake(port1, r1.stdout));
  assert.equal(r1.status, 0, r1.stderr);
  assert.match(r1.stdout, /up on :/);
  // A tab that never becomes ready is not called a broken build until the wait (BP_SHOT_TIMEOUT) has passed, and no browser is left up.
  const port2 = await freePort(); const started = Date.now();
  const r2 = await bpAsync(['launch', '--profile', path.join(dir, 'p2')], { BP_PORT: port2, BP_CHROME: browser, BP_SHOT_TIMEOUT: '1500', FAKE_WARMUP: '600000', HOME: dir });
  t.after(() => stopFake(port2, r2.stdout));
  assert.equal(r2.status, 1);
  assert.ok(Date.now() - started >= 1500, 'launch gave up before the wait was over');
  assert.match(r2.stderr, /-32603.*still failing after/);
  assert.equal(await portAnswers(port2), false, 'the browser was left running');
});

// Chrome keeps the key for a profile's cookies in the macOS Keychain ("Chrome Safe Storage"), and reading it there puts a Keychain dialog on
// the user's screen: for a build macOS has not seen yet, and for every launch under another HOME (compose's own tests run under a temp one).
test('launch starts Chromium with a mock keychain, so it never asks for the user\'s Keychain', async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-keychain-')); t.after(() => rmSync(dir, { recursive: true, force: true }));
  const port = await freePort(); const browser = path.join(dir, 'chrome'); fakeBrowser(browser, 'ok', 'FakeChrome/157');
  const args = path.join(dir, 'args.json');
  const r = await bpAsync(['launch', 'http://app.test:3000', '--headless', '--profile', path.join(dir, 'profile')], { BP_PORT: port, BP_CHROME: browser, BP_SHOT_TIMEOUT: '3000', FAKE_ARGS: args, HOME: dir });
  t.after(() => stopFake(port, r.stdout));
  assert.equal(r.status, 0, r.stderr);
  const argv = JSON.parse(readFileSync(args, 'utf8'));
  for (const flag of ['--use-mock-keychain', '--password-store=basic']) assert.ok(argv.includes(flag), `launch did not pass ${flag}: ${argv.join(' ')}`);
});

// A fake browser that stays up for a test of its own: its port, a log of every CDP message it got, and a way to read that log.
const fakeUp = async (t, { shot = 'ok', env = {}, url } = {}) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'bp-fake-')); t.after(() => rmSync(dir, { recursive: true, force: true }));
  const port = await freePort(); const browser = path.join(dir, 'chrome'); fakeBrowser(browser, shot, 'FakeChrome/157');
  const log = path.join(dir, 'cdp.log'); writeFileSync(log, '');
  const child = spawn(browser, [`--remote-debugging-port=${port}`, ...(url ? [url] : [])], { stdio: 'ignore', env: { ...process.env, FAKE_LOG: log, ...env } }); t.after(() => child.kill('SIGKILL'));
  for (let i = 0; i < 40 && !await portAnswers(port); i++) await new Promise((r) => setTimeout(r, 50));
  return { dir, port, log, sent: () => readFileSync(log, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) };
};

test('click moves with no button, always releases, and a call that gets no answer fails naming it', async (t) => {
  const f = await fakeUp(t, { env: { FAKE_HANG: 'Input.dispatchMouseEvent:mousePressed' } });
  const started = Date.now();
  const r = await bpAsync(['click', 'about:blank', '10', '20'], { BP_PORT: f.port, BP_CDP_TIMEOUT: '1000' });
  assert.equal(r.status, 1);
  assert.match(r.stderr, /Input\.dispatchMouseEvent \(mousePressed\) got no answer in 1s/);
  assert.ok(Date.now() - started < 10000);
  const mouse = f.sent().filter((m) => m.method === 'Input.dispatchMouseEvent').map((m) => [m.params.type, m.params.button]);
  assert.deepEqual(mouse, [['mouseMoved', 'none'], ['mousePressed', 'left'], ['mouseReleased', 'left']]);
});

test('every command gives up on a call that gets no answer and names it, and eval, shot and snap bring their tab to the front', async (t) => {
  const f = await fakeUp(t, { env: { FAKE_HANG: 'Runtime.evaluate' } });
  const r = await bpAsync(['eval', 'about:blank', '1'], { BP_PORT: f.port, BP_CDP_TIMEOUT: '800' });
  assert.equal(r.status, 1);
  assert.match(r.stderr, /Runtime\.evaluate got no answer in 0\.8s/);
  const g = await fakeUp(t);
  for (const argv of [['eval', 'about:blank', '1'], ['shot', 'about:blank', path.join(g.dir, 's.png')], ['snap', 'about:blank']]) await bpAsync(argv, { BP_PORT: g.port, BP_CDP_TIMEOUT: '800' });
  const methods = g.sent().map((m) => m.method);
  assert.equal(methods.filter((m) => m === 'Target.activateTarget').length, 3);
  assert.ok(methods.indexOf('Target.activateTarget') < methods.indexOf('Page.captureScreenshot'));
});

test('clicktext, snap and hosts reach closed shadow roots and cross-site iframes, clicktext presses with a trusted click, and a click that opens a tab says so', { skip: !existsSync(CHROME) && 'Playwright Chromium not installed' }, async (t) => {
  const pages = {
    '/page.html': `<title>closedtest</title><body style="margin:0"><script>
      window.hits = []; window.addEventListener('message', (m) => window.hits.push(String(m.data)));
      const closed = document.body.appendChild(document.createElement('div')).attachShadow({ mode: 'closed' });
      closed.innerHTML = '<button id=c style="position:absolute;left:20px;top:40px;width:160px;height:40px">Allow closed</button><iframe style="position:absolute;left:20px;top:100px;width:220px;height:60px" src="http://localhost:' + location.port + '/frame.html"></iframe>';
      closed.getElementById('c').addEventListener('click', (e) => window.hits.push('closed:' + e.isTrusted));
      const open = document.body.appendChild(document.createElement('div')).attachShadow({ mode: 'open' });
      open.innerHTML = '<button id=o style="position:absolute;left:300px;top:40px;width:160px;height:40px">Allow open</button>';
      open.getElementById('o').addEventListener('click', (e) => window.hits.push('open:' + e.isTrusted));
      document.body.insertAdjacentHTML('beforeend', '<button id=w style="position:absolute;left:300px;top:200px;width:120px;height:40px" onclick="window.open(\\'/other.html\\')">Open tab</button>');
      window.frames_ = 0; (function f() { frames_++; requestAnimationFrame(f); })();
    </script>`,
    '/frame.html': `<button style="width:200px;height:40px" onclick="parent.postMessage('iframe:' + event.isTrusted, '*')">Press frame</button>`,
    '/other.html': '<title>othertab</title>other',
  };
  const server = createServer((req, res) => { const body = pages[req.url.split('?')[0]]; res.statusCode = body ? 200 : 404; res.setHeader('content-type', 'text/html'); res.end(body || ''); });
  await new Promise((r) => server.listen(0, '127.0.0.1', r)); t.after(() => server.close());
  const profile = mkdtempSync(path.join(tmpdir(), 'bp-closed-'));
  const chrome = spawn(CHROME, ['--headless=new', `--user-data-dir=${profile}`, '--no-first-run', ...NO_KEYCHAIN, '--remote-debugging-port=0', 'about:blank'], { stdio: 'ignore' });
  t.after(() => stopChrome(chrome, profile));
  const portFile = path.join(profile, 'DevToolsActivePort'); let port;
  for (let i = 0; i < 40 && !port; i++) { await new Promise((r) => setTimeout(r, 250)); port = existsSync(portFile) && readFileSync(portFile, 'utf8').match(/^\d+/)?.[0]; }
  assert.ok(port, 'Chrome wrote no DevToolsActivePort');
  const env = { BP_PORT: port };
  // Not spawnSync: the test's own server has to keep answering the browser while bp runs.
  const bp = (argv) => bpAsync(argv, env);
  assert.equal((await bp(['open', `http://127.0.0.1:${server.address().port}/page.html`, '--wait', '1500'])).status, 0);
  const hits = async () => JSON.parse((await bp(['eval', 'page.html', 'JSON.stringify(window.hits)'])).stdout);
  // The trusted click lands on controls the old walk never saw: a closed root, an open one, an iframe of another site inside the closed root.
  for (const label of ['Allow closed', 'Allow open', 'Press frame']) {
    const r = await bp(['clicktext', 'page.html', label, '--wait', '200']);
    assert.equal(r.status, 0, r.stderr); assert.match(r.stdout, /^clicked BUTTON .* at \d+,\d+/, `${label}: ${r.stdout}`);
  }
  assert.deepEqual(await hits(), ['closed:true', 'open:true', 'iframe:true']);
  assert.match((await bp(['clicktext', 'page.html', 'no such label', '--wait', '50'])).stdout, /^not found/);
  const snap = (await bp(['snap', 'page.html'])).stdout;
  assert.match(snap, /\(100,60\) "Allow closed" #c/); assert.match(snap, /\(380,60\) "Allow open" #o/); assert.match(snap, /"Press frame"/);
  const hosts = (await bp(['hosts', 'page.html', '--min', '1'])).stdout;
  assert.match(hosts, /2 shadow hosts/); assert.match(hosts, /\(100,60\) "Allow closed"/);
  // --host limits snap to one shadow root.
  assert.doesNotMatch((await bp(['snap', 'page.html', '--host', 'body > div:nth-of-type(2)'])).stdout, /Allow closed/);
  // A click that opens a tab names it and leaves the clicked tab in front, so its frames keep running.
  const c = await bp(['click', 'page.html', '360', '220']);
  assert.match(c.stdout, /opened a tab: \w{8} http:\/\/127\.0\.0\.1:\d+\/other\.html\nthe clicked tab \w{8} is back in front/, c.stdout);
  assert.equal((await bp(['eval', 'page.html', 'new Promise(r => requestAnimationFrame(() => r(document.visibilityState)))'])).stdout.trim(), 'visible');
  // eval on the new tab brings that one to the front.
  assert.equal((await bp(['eval', 'other.html', 'document.visibilityState'])).stdout.trim(), 'visible');
});
