import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, chmodSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { createServer } from 'node:http';
import path from 'node:path';
import { requireSeal } from '../fixtures/sealed.mjs';
import { formText } from '../bin/form.mjs';

// No test in this file ends a process: not the test, not a stand-in, not bp while it is under test. Whatever a test starts ends by
// itself. A launch, a browser a test would have to stop, a command that hangs until bp gives up: none of that is tested here; it is
// checked by hand. Do not add such a test.
// On top of that the run is sealed: it refuses to start unless the operating system keeps its signals in (see fixtures/sealed.mjs).
requireSeal();

const BP = path.resolve(import.meta.dirname, '../bin/bp.mjs');
// What every bp of this file runs with: no browser host, whatever the developer's shell or config says (an empty BP_HOST is read before
// config.json), and a directory of this file's own for what bp keeps by port (BP_TMP, /tmp outside the tests), so a session file someone
// left in /tmp for a port the OS hands out here never reaches a test.
const TMP = mkdtempSync('/tmp/bpt-'); after(() => rmSync(TMP, { recursive: true, force: true }));
const base = () => ({ ...process.env, BP_HOST: '', BP_TMP: TMP });
const bp = (args, env = {}, cwd = tmpdir()) => spawnSync(process.execPath, [BP, ...args], { cwd, encoding: 'utf8', env: { ...base(), ...env } });
const freePort = () => new Promise((resolve) => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(String(port))); }); });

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
// auth.json's old top-level TypeSafe key stays out of the child: Jev bills to the workspace's OpenRouter key.
const all = (or) => ({ OPENROUTER_API_KEY: or, TEXT_MODEL_API_KEY: or });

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

test('record watches every matching page tab, honours the substring and --exclude, and names the tab in each index line', async () => {
  const { recordTabs, recordLine } = await import('../bin/record.mjs');
  const tabs = [
    { type: 'page', targetId: 'AAAA1111BBBB', url: 'chrome-extension://x/installed.html', title: 'Installed' },
    { type: 'page', targetId: 'CCCC2222DDDD', url: 'https://jobs.test/post/1', title: 'Job' },
    { type: 'page', targetId: 'EEEE3333FFFF', url: 'https://app.test/', title: 'App' },
    { type: 'service_worker', targetId: 'GGGG', url: 'https://app.test/sw.js', title: '' },
  ];
  assert.deepEqual(recordTabs(tabs, '', null).map((t) => t.targetId), ['AAAA1111BBBB', 'CCCC2222DDDD', 'EEEE3333FFFF']);
  assert.deepEqual(recordTabs(tabs, 'test/', null).map((t) => t.targetId), ['CCCC2222DDDD', 'EEEE3333FFFF']);
  assert.deepEqual(recordTabs(tabs, '', /installed/).map((t) => t.targetId), ['CCCC2222DDDD', 'EEEE3333FFFF']);
  assert.equal(recordLine(new Date('2026-01-01T04:05:06Z'), '003.png', tabs[1]), '04:05:06 003.png [CCCC2222] https://jobs.test/post/1 | Job');
});


test('a record in a folder that already has frames numbers after the highest one, so no frame is overwritten', async () => {
  const { lastFrame } = await import('../bin/record.mjs');
  const dir = mkdtempSync('/tmp/bpt-');
  try {
    assert.equal(lastFrame(dir), 0);
    for (const f of ['001.png', '002.png', '016.png', 'index.md', 'notes.png', '1000.png']) writeFileSync(path.join(dir, f), 'x');
    assert.equal(lastFrame(dir), 1000);
    rmSync(path.join(dir, '1000.png'));
    assert.equal(lastFrame(dir), 16);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

// Just enough of a page for formText: elements with a class, a parent and a text, and the `[class*="..."]` lists it looks them up by.
const el = (cls, children = [], props = {}) => {
  const e = { cls, children, parentElement: null, type: 'text', value: '', getBoundingClientRect: () => ({ height: 20 }), ...props };
  e.innerText = props.innerText ?? children.map((c) => c.innerText).join('');
  for (const c of children) c.parentElement = e;
  const is = (x, sel) => [...sel.matchAll(/\[class\*="([^"]+)"\]/g)].some((m) => x.cls.includes(m[1]));
  e.closest = (sel) => (is(e, sel) ? e : e.parentElement?.closest(sel) ?? null);
  e.querySelector = (sel) => { for (const c of children) { const hit = is(c, sel) ? c : c.querySelector(sel); if (hit) return hit; } return null; };
  return e;
};

test('form reports a react-select by the value it shows, with and without a class prefix', () => {
  const inputs = [];
  const field = (name, control, ...shown) => {
    const input = el('', [], { name }); inputs.push(input);
    el(control, [el('value-box', [...shown, el('input-box', [input])])]);
  };
  const named = 'select__control css-13cymwt-control'; const plain = 'css-13cymwt-control';
  field('one', named, el('select__single-value css-1dimb5e-singleValue', [], { innerText: 'Yes' }));
  field('none', named, el('select__placeholder css-1jqq78o-placeholder', [], { innerText: 'Select...' }));
  field('plain', plain, el('css-1dimb5e-singleValue', [], { innerText: 'No' }));
  field('many', plain, el('css-1p3m7a8-multiValue', [], { innerText: 'Red' }), el('css-1p3m7a8-multiValue', [], { innerText: 'Blue' }));
  inputs.push(el('form-control', [], { name: 'native' }), el('', [], { name: 'typed', value: 'abc' }), el('', [], { name: 'tick', type: 'checkbox', value: 'on', checked: false }));
  assert.deepEqual(formText({ querySelectorAll: () => inputs }).split('\n'), ['fields 7 filled 4', 'text "one" => [filled 3]', 'text "none" => [empty]', 'text "plain" => [filled 2]',
    'text "many" => [filled 7]', 'text "native" => [empty]', 'text "typed" => [filled 3]', 'checkbox "tick" => false']);
});
