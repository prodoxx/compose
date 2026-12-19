#!/usr/bin/env node
// bp: drive a Chromium over raw CDP. No dependencies. Node 22+.
// Usage: bp <command> [args]   (bp help)
import { writeFileSync, appendFileSync, mkdirSync, existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { recordTabs, recordLine, lastFrame } from './record.mjs';
import { formText } from './form.mjs';
import path from 'node:path';
import { HostError, withLock, endStrays, remote, hostName, localRuns, waitingOn, paths, ssh, openMaster, closeMaster, checkHost, needProfile, openPaths, startRemote, stopRemote, portOwner, readSession, writeSession, dropSession, paneInUse, reconnect, lostSession, copyTo, loadSession, install, within, beforeClose, keepMaster, stopping } from './remote.mjs';

// No default port: a shared default let a teammate attach to the product owner's own browser. Every command names its own port.
const PORT = process.env.BP_PORT;
// A port from 1 to 65535, written plainly: 0 (or 00) would be no port at all, and kill's pattern for it would match other tools' processes.
const portOk = (p) => /^[1-9]\d{0,4}$/.test(p || '') && Number(p) <= 65535;
const needPort = () => { if (!portOk(PORT)) throw new Error(`set BP_PORT to a debugging port only you use, from 1 to 65535 (a browser you did not launch on it is not yours to attach to)${PORT ? `; ${JSON.stringify(PORT)} is not one` : ''}`); };
// While a browser is open on the browser host, compose marks the terminal pane it was launched from (the Herdr app, Rex, herdr), so
// the product owner sees where a hand test runs: `compose browser --mark <host>` marks the pane this command runs in and prints its id,
// `--unmark <pane>` takes the mark off. bp works the same without it: no compose beside bp, no terminal host, or a call that fails.
const tellCompose = (...args) => {
  const compose = path.resolve(import.meta.dirname, '../../bin/compose');
  if (!existsSync(compose)) return '';
  const r = spawnSync(compose, ['browser', ...args], { encoding: 'utf8', timeout: 15000, stdio: ['ignore', 'pipe', 'ignore'] });
  return r.status === 0 && /^[\w:][\w:.-]{0,79}$/.test(r.stdout.trim()) ? r.stdout.trim() : '';
};
const unmark = (pane) => { if (pane && !paneInUse(pane)) tellCompose('--unmark', pane); };
// Playwright's builds on macOS, newest first. Chrome 154+ ignores --load-extension, so the branded browser cannot be used for extension runs.
const pwDir = () => `${process.env.HOME}/Library/Caches/ms-playwright`;
const pwBuilds = (prefix) => (existsSync(pwDir()) ? readdirSync(pwDir()).filter((d) => d.startsWith(`${prefix}-`) && /^\d+$/.test(d.slice(prefix.length + 1))).sort((a, b) => b.slice(prefix.length + 1) - a.slice(prefix.length + 1)) : []);
const pwArch = () => (process.arch === 'arm64' ? 'arm64' : 'x64');
// Every browser a launch may try, in order. BP_CHROME is the one explicit choice and the only candidate. Otherwise a build that cannot
// take a screenshot is followed by the next one, so one broken Chromium build does not stop every shot on the machine. The headless
// shell loads no extension and shows no window, so it is a candidate only for a headless launch without --ext.
const candidates = ({ headless, ext }) => {
  if (process.env.BP_CHROME) return [{ bin: process.env.BP_CHROME, shell: false }];
  return [...pwBuilds('chromium').map((v) => ({ bin: `${pwDir()}/${v}/chrome-mac-${pwArch()}/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing`, shell: false })),
    ...(headless && !ext ? pwBuilds('chromium_headless_shell').map((v) => ({ bin: `${pwDir()}/${v}/chrome-headless-shell-mac-${pwArch()}/chrome-headless-shell`, shell: true })) : [])].filter((c) => existsSync(c.bin));
};
// Chrome encrypts a profile's cookies and saved passwords with a key it keeps in the OS keychain ("Chrome Safe Storage" on macOS), and
// reading it there puts a Keychain dialog on the user's screen whenever macOS does not know the caller: a Chromium build it has not seen
// yet (and that Chrome loads no http page until the dialog is answered), or any launch under another HOME, where no login keychain is
// found (compose's own tests run under a temp one). A bp profile is a test profile, so every launch gets the flags Playwright passes to
// the same builds: Chrome uses a fixed key and never asks (--password-store=basic is the same for gnome-keyring and kwallet on Linux).
const NO_KEYCHAIN = ['--use-mock-keychain', '--password-store=basic'];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Every CDP call gives up after BP_CDP_TIMEOUT ms (default 30000) with an error that names the call, so a page that stops answering
// (a tab hidden behind another, a page stuck in a dialog) fails the command instead of holding the caller for ever.
const CDP_MS = () => Number(process.env.BP_CDP_TIMEOUT) || 30000;
// A mouse event is answered at once by a page that is alive, so waiting long for one only delays the report.
const INPUT_MS = () => Math.min(6000, CDP_MS());
// A browser on the browser host answers through this Mac's forward. When it does not, and this port has a session file, the shared
// connection is reopened once (`again`) and the browser asked again; a launch waiting for its own new browser passes `again: false`.
async function connect({ again = true } = {}) {
  needPort();
  const version = async () => (await fetch(`http://127.0.0.1:${PORT}/json/version`, { signal: AbortSignal.timeout(5000) })).json();
  let v;
  try { v = await version(); } catch (e) {
    if (!again) throw e;
    // No browser and no session to bring back: say so, not just "fetch failed".
    if (!existsSync(paths(PORT).session)) throw new Error(`no browser answers on :${PORT} (${e.cause?.code || e.message}): bp launch starts one`);
    await reconnect(PORT);
    try { v = await version(); } catch (e2) { throw lostSession(readSession(PORT)?.host, PORT, `the connection is open again, but the browser does not answer (${e2.cause?.code || e2.message}); it may have been closed on the host`); }
  }
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(v.webSocketDebuggerUrl); let id = 0; const pending = new Map();
    const opening = setTimeout(() => reject(new Error(`the browser on :${PORT} did not open its debugging websocket in 5s`)), 5000);
    // `timeout` (ms) rejects with `timedOut` set when the browser never answers; BP_CDP_TIMEOUT is the limit when a call names none.
    ws.onopen = () => { clearTimeout(opening); resolve({ send: (method, params = {}, sessionId, timeout = CDP_MS()) => new Promise((res, rej) => { if (ws.readyState !== WebSocket.OPEN) return rej(Object.assign(new Error(`the browser on :${PORT} closed its debugging connection`), { closed: true })); const msg = { id: ++id, method, params }; if (sessionId) msg.sessionId = sessionId;
      const call = params.type && /^Input\./.test(method) ? `${method} (${params.type})` : method;
      const timer = setTimeout(() => { pending.delete(msg.id); rej(Object.assign(new Error(`${call} got no answer in ${timeout / 1000}s`), { timedOut: true, method })); }, timeout);
      pending.set(msg.id, { res: (v) => { clearTimeout(timer); res(v); }, rej: (e) => { clearTimeout(timer); rej(e); } }); ws.send(JSON.stringify(msg)); }), close: () => ws.close() }); };
    ws.onerror = (e) => { clearTimeout(opening); reject(e); };
    // A browser that went away (bp kill, a crash) answers nothing again: fail every waiting call at once, so a caller such as `record` sees it
    ws.onclose = () => { for (const p of pending.values()) p.rej(Object.assign(new Error(`the browser on :${PORT} closed its debugging connection`), { closed: true })); pending.clear(); };
    ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && pending.has(d.id)) { const p = pending.get(d.id); pending.delete(d.id); d.error ? p.rej(new Error(JSON.stringify(d.error))) : p.res(d.result); } };
  });
}
// A tab behind another is hidden: its frames stop (requestAnimationFrame never fires, so an eval that waits for one hangs) and a capture may
// never answer. So every command that works in a tab brings it to the front first, unless it says `front: false`.
async function target(b, sel, { front = true } = {}) {
  const { targetInfos } = await b.send('Target.getTargets');
  const pages = targetInfos.filter((t) => t.type === 'page');
  const t = sel ? pages.find((x) => x.targetId.startsWith(sel) || x.url.includes(sel)) : pages[0];
  if (!t) throw new Error(`no page target matching "${sel}"`);
  if (front) await b.send('Target.activateTarget', { targetId: t.targetId });
  const { sessionId } = await b.send('Target.attachToTarget', { targetId: t.targetId, flatten: true });
  return { t, s: sessionId };
}
const evalIn = async (b, s, expression) => { const r = await b.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }, s); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'eval error'); return r.result.value; };
// A browser that never answers Page.captureScreenshot (Chrome for Testing 149 on macOS did not) must not hold the caller until something kills it.
const SHOT_MS = () => Number(process.env.BP_SHOT_TIMEOUT) || 15000;
const capture = async (b, s, timeout = SHOT_MS()) => {
  try { return (await b.send('Page.captureScreenshot', { format: 'png' }, s, timeout)).data; } catch (e) {
    if (!e.timedOut) throw e;
    const product = await b.send('Browser.getVersion', {}, undefined, 3000).then((v) => v.product, () => 'this browser');
    throw Object.assign(new Error(`${product} never answered Page.captureScreenshot in ${timeout / 1000}s, so it cannot take screenshots`), { noShots: true });
  }
};
const shot = async (b, s, file) => {
  mkdirSync(path.dirname(file), { recursive: true });
  try { writeFileSync(file, Buffer.from(await capture(b, s), 'base64')); } catch (e) {
    if (e.noShots) e.message += `: launch another build with BP_CHROME=<path> (a branded Chrome works for shots that need no extension), or raise BP_SHOT_TIMEOUT (ms) if the page is only slow`;
    throw e;
  }
  return file;
};

// Reading a page goes root by root. A root is a document or a shadow root, and `pageRoots` lists every one of them: the open and the closed
// shadow roots and the same-process iframes come from one DOM.getDocument({depth: -1, pierce: true}), and an out-of-process iframe (a
// cross-site or extension page) is read through its own session, which Chrome only gives to a session attached to that iframe's target.
// The functions below run inside one root (`this`) and do not look past its boundary, since the next root in the list is the one that does.
const OOP_DEPTH = 4;  // how many out-of-process iframes deep a page is followed
const attr = (n, name) => { const a = n.attributes || []; for (let i = 0; i < a.length; i += 2) if (a[i] === name) return a[i + 1]; return ''; };
async function pageRoots(b, s) {
  const { targetInfos } = await b.send('Target.getTargets');
  const oop = new Set(targetInfos.filter((t) => t.type === 'iframe').map((t) => t.targetId));
  const roots = [];
  // `far` is the chain of out-of-process iframe elements (each in the session that holds it) between this session and the tab;
  // `near` is the iframe element of a same-process iframe document, in this session; `parent` is the root this one sits in.
  const read = async (sess, far, depth, path, parent) => {
    const { root } = await b.send('DOM.getDocument', { depth: -1, pierce: true }, sess);
    const add = (n, kind, p, near, host, up) => { const r = { s: sess, nodeId: n.nodeId, kind, path: p, far, near, host, parent: up }; roots.push(r); return r; };
    const walk = async (n, p, near, cur) => {
      for (const sr of n.shadowRoots || []) {
        if (sr.shadowRootType === 'user-agent') continue;
        const q = p + '>' + (attr(n, 'id') ? '#' + attr(n, 'id') : n.localName);
        await walk(sr, q, near, add(sr, 'shadow', q, near, n, cur));
      }
      for (const c of n.children || []) await walk(c, p, near, cur);
      if (n.contentDocument) { const q = p + '>iframe'; await walk(n.contentDocument, q, n.nodeId, add(n.contentDocument, 'document', q, n.nodeId, n, cur)); }
      else if (n.nodeName === 'IFRAME' && n.frameId && oop.has(n.frameId) && depth < OOP_DEPTH) {
        try { const { sessionId } = await b.send('Target.attachToTarget', { targetId: n.frameId, flatten: true }); await read(sessionId, [...far, { s: sess, nodeId: n.nodeId }], depth + 1, p + '>iframe', cur); } catch {}
      }
    };
    await walk(root, path, 0, add(root, 'document', path, 0, null, parent));
  };
  await read(s, [], 0, '', null);
  return roots;
}
// The top-left corner of a box: its content quad, in the viewport of the session that holds the node.
const corner = async (b, sess, nodeId) => { const { model } = await b.send('DOM.getBoxModel', { nodeId }, sess); return [model.content[0], model.content[1]]; };
// The offset that turns a coordinate in this root's own viewport into one in the tab's viewport, which is where Input events go. A box
// model is already in the viewport of its session's top frame, so a same-process iframe adds nothing for it (`local: false`) and does for
// a getBoundingClientRect read inside the iframe (`local: true`). Null when an iframe on the way has no box (display: none).
async function rootOffset(b, r, local) {
  let x = 0; let y = 0;
  try {
    for (const o of r.far) { const [cx, cy] = await corner(b, o.s, o.nodeId); x += cx; y += cy; }
    if (local && r.near) { const [cx, cy] = await corner(b, r.s, r.near); x += cx; y += cy; }
  } catch { return null; }
  return { x, y };
}
// Runs `fn` with `this` = the root (a Document or ShadowRoot). `by: false` returns a remote object (with an objectId) instead of a value.
async function inRoot(b, r, fn, args = [], by = true) {
  const { object } = await b.send('DOM.resolveNode', { nodeId: r.nodeId }, r.s);
  const x = await b.send('Runtime.callFunctionOn', { objectId: object.objectId, functionDeclaration: fn.toString(), arguments: args.map((value) => ({ value })), returnByValue: by }, r.s);
  if (x.exceptionDetails) throw new Error(x.exceptionDetails.exception?.description || 'eval error');
  return x.result;
}
// Interactive elements of one root, with their centres shifted by (ox, oy).
function snapRoot(ox, oy, p) {
  const out = []; const seen = new Set();
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const txt = (e) => (e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.innerText || e.value || e.getAttribute('title') || '').trim().replace(/\s+/g, ' ').slice(0, 90);
  for (const e of this.querySelectorAll('*')) {
    const role = e.getAttribute('role');
    if (!/^(A|BUTTON|INPUT|SELECT|TEXTAREA)$/.test(e.tagName) && !/button|link|tab|menuitem|option|checkbox|radio|switch|textbox|combobox/.test(role || '') && !e.hasAttribute('contenteditable')) continue;
    if (!vis(e)) continue; const r = e.getBoundingClientRect();
    const k = e.tagName + '|' + txt(e) + '|' + Math.round(r.x) + ',' + Math.round(r.y); if (seen.has(k)) continue; seen.add(k);
    out.push({ tag: e.tagName.toLowerCase(), type: e.type || role || '', text: txt(e), id: e.id || '', x: Math.round(ox + r.x + r.width / 2), y: Math.round(oy + r.y + r.height / 2), checked: e.checked ?? e.getAttribute('aria-checked') ?? null, path: p });
  }
  return out;
}
const PAGE_JS = '({ url: location.href, title: document.title, vw: innerWidth, vh: innerHeight })';
// With --host <css>, only the shadow root of that element and whatever sits inside it; the whole page when the element has none.
function limitToHost(roots, hostNodeId, sess) {
  const first = roots.find((r) => r.kind === 'shadow' && r.s === sess && r.host.nodeId === hostNodeId);
  if (!first) return roots;
  const inside = (r) => { for (let q = r; q; q = q.parent) if (q === first) return true; return false; };
  return roots.filter(inside);
}
const snapPage = async (b, s, hostSel) => {
  const info = await evalIn(b, s, PAGE_JS); let roots = await pageRoots(b, s);
  if (hostSel) { const { nodeId } = await b.send('DOM.querySelector', { nodeId: roots[0].nodeId, selector: hostSel }, s).catch(() => ({})); if (nodeId) roots = limitToHost(roots, nodeId, s); }
  const els = [];
  for (const r of roots) { const o = await rootOffset(b, r, true); if (o) els.push(...(await inRoot(b, r, snapRoot, [o.x, o.y, r.path])).value); }
  return { ...info, n: els.length, els: els.slice(0, 300).map((e, i) => ({ i, ...e })) };
};
// Text + controls of one shadow root (this) whose text is long enough; null for a short one.
function hostRoot(ox, oy, min) {
  const txt = (e) => (e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.innerText || e.value || '').trim().replace(/\s+/g, ' ').slice(0, 90);
  const h = this.host; const rc = h.getBoundingClientRect(); const text = (this.textContent || '').replace(/\s+/g, ' ').trim(); if (text.length < min) return null;
  const els = []; for (const e of this.querySelectorAll('button,a,input,select,textarea,[role=button],[role=tab],[role=switch],[role=checkbox],[role=radio],[role=combobox]')) { const b = e.getBoundingClientRect(); const cs = getComputedStyle(e); if (b.width < 2 || b.height < 2 || cs.visibility === 'hidden') continue; els.push({ tag: e.tagName.toLowerCase(), type: e.type || e.getAttribute('role') || '', text: txt(e), id: e.id || '', x: Math.round(ox + b.x + b.width / 2), y: Math.round(oy + b.y + b.height / 2) }); }
  return { host: h.tagName.toLowerCase() + (h.id ? '#' + h.id : '') + (typeof h.className === 'string' && h.className ? '.' + h.className.split(' ')[0] : ''), box: Math.round(ox + rc.x) + ',' + Math.round(oy + rc.y) + ' ' + Math.round(rc.width) + 'x' + Math.round(rc.height), text: text.slice(0, 2500), els };
}
// `el.shadowRoot` is null for a closed root, so `eval --closed` first hands the page every shadow root of the tab as a WeakMap, host -> root,
// on `globalThis.__bpClosed`: `el.shadowRoot || __bpClosed.get(el)`. The roots come from the piercing read, which does see closed ones.
async function exposeClosed(b, s) {
  for (const r of (await pageRoots(b, s)).filter((x) => x.kind === 'shadow' && x.s === s)) await inRoot(b, r, function () { (globalThis.__bpClosed ||= new WeakMap()).set(this.host, this); });
}
const hostsPage = async (b, s, min) => {
  const hs = [];
  for (const r of (await pageRoots(b, s)).filter((x) => x.kind === 'shadow')) { const o = await rootOffset(b, r, true); if (!o) continue; const h = (await inRoot(b, r, hostRoot, [o.x, o.y, min])).value; if (h) hs.push({ i: hs.length, ...h }); }
  return hs;
};
// The first element in this root whose text matches `re` (the candidates clicktext always had), as its closest button-like ancestor.
function findText(re) {
  const rx = new RegExp(re, 'i');
  const e = [...this.querySelectorAll('button,a,[role=button],[role=tab],label,span,div')].find((x) => x.children.length <= 2 && rx.test((x.textContent || '').trim()) && x.getBoundingClientRect().width > 4);
  return e ? (e.closest('button,a,[role=button],[role=tab],label') || e) : null;
}
function describeEl() { return this.tagName + ' ' + JSON.stringify((this.textContent || '').trim().slice(0, 60)); }
// Where the first match of `re` is, as a point in the tab's viewport to press with a trusted mouse click: the centre of its box. Null when
// no root has a match.
async function findTextAt(b, s, re) {
  for (const r of await pageRoots(b, s)) {
    const el = await inRoot(b, r, findText, [re], false);
    if (!el.objectId) continue;
    const text = await b.send('Runtime.callFunctionOn', { objectId: el.objectId, functionDeclaration: describeEl.toString(), returnByValue: true }, r.s).then((x) => x.result.value);
    await b.send('DOM.scrollIntoViewIfNeeded', { objectId: el.objectId }, r.s).catch(() => {});
    const { model } = await b.send('DOM.getBoxModel', { objectId: el.objectId }, r.s);
    const o = await rootOffset(b, r, false); if (!o) throw new Error(`found ${text}, but an iframe it is in has no box to click through`);
    const q = model.content; const x = Math.round(o.x + (q[0] + q[2] + q[4] + q[6]) / 4); const y = Math.round(o.y + (q[1] + q[3] + q[5] + q[7]) / 4);
    const { vw, vh } = await evalIn(b, s, PAGE_JS);
    if (x < 0 || y < 0 || x >= vw || y >= vh) throw new Error(`found ${text} at ${x},${y}, outside the ${vw}x${vh} viewport, so a click cannot reach it`);
    return { text, x, y };
  }
  return null;
}
const printEls = (els) => els.forEach((e) => console.log(String(e.i ?? '').padStart(3), e.tag.padEnd(8), String(e.type).padEnd(9), `(${e.x},${e.y})`, JSON.stringify(e.text), e.id ? '#' + e.id : '', e.checked != null ? '[' + e.checked + ']' : ''));

// Stops a browser `launch` started, helpers and all (it leads its own process group), and returns once it has exited: SIGKILL after 3s.
const stopBrowser = async (child, exited) => {
  for (const [sig, ms] of [['SIGTERM', 3000], ['SIGKILL', 3000]]) {
    try { process.kill(-child.pid, sig); } catch {}
    if (await Promise.race([exited.then(() => true), sleep(ms).then(() => false)])) return;
  }
};

// What a launch proves: the tab it opened (the launch URL, not whichever page is listed first, which on a reused profile is a restored tab
// that may still be loading) takes a screenshot. A capture that errors is tried again for BP_SHOT_TIMEOUT ms, since a tab that is not ready
// fails the capture with -32603 and takes it a moment later; only a build that never answers one (`noShots`), or is still failing when the
// time is up, is called broken. Returns the browser's product string.
async function firstShot(first, bin, gone) {
  const href = (() => { try { return new URL(first).href; } catch { return first; } })();
  const start = Date.now(); const limit = SHOT_MS(); let last = `the tab for ${first} never opened`;
  while (!gone() && Date.now() - start < limit) {
    let b;
    try {
      b = await connect({ again: false });
      const pages = (await b.send('Target.getTargets')).targetInfos.filter((t) => t.type === 'page');
      const mine = pages.filter((t) => t.url === first || t.url === href);
      // The launch URL may have redirected away; once the browser has had a moment, any page that can take a shot proves the build.
      const tries = mine.length ? mine : Date.now() - start > Math.min(3000, limit / 2) ? pages : [];
      if (!tries.length) last = `the tab for ${first} never opened`;
      for (const t of tries) {
        try {
          const { sessionId } = await b.send('Target.attachToTarget', { targetId: t.targetId, flatten: true });
          await capture(b, sessionId);
          return await b.send('Browser.getVersion', {}, undefined, 3000).then((v) => v.product, () => path.basename(bin));
        } catch (e) { if (e.noShots) throw e; last = e.message; }
      }
    } catch (e) { if (e.noShots) throw e; last = e.message; } finally { b?.close(); }
    await sleep(250);
  }
  throw new Error(`${last} (still failing after ${Math.round((Date.now() - start) / 1000)}s)`);
}

// A click: the pointer moves with no button down (a move with `left` is a drag move), presses and releases. The release is always sent, even
// when the press got no answer, so a page is never left holding a pressed button. Every event has its own short time limit.
// `count` is the click's clickCount: 2 makes the second click of a double click, which a page sees as a dblclick.
async function clickAt(b, s, x, y, count = 1) {
  await b.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', buttons: 0 }, s, INPUT_MS());
  let failure;
  try { await b.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: count }, s, INPUT_MS()); } catch (e) { failure = e; }
  try { await b.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: count }, s, INPUT_MS()); } catch (e) { failure ??= e; }
  if (failure) throw failure;
}
// --times n --gap ms: n clicks in this one process, each a whole move, press and release before the next, each with the next clickCount.
const repeats = (flags) => {
  const times = flags.times === undefined ? 1 : Number(String(flags.times)), gap = flags.gap === undefined ? 0 : Number(String(flags.gap));  // a flag with no value is `true`: not a number
  if (!Number.isInteger(times) || times < 1 || times > 20) throw new Error('--times takes a whole number from 1 to 20');
  if (!(gap >= 0 && gap <= 10000)) throw new Error('--gap takes milliseconds from 0 to 10000');
  return { times, gap };
};
// Clicks the point `find` gives (null: nothing to click) under the tab's own lock, so two bp commands on one tab never interleave their
// presses and releases, and each names only the tabs its own clicks opened (the set of tabs is read inside the lock).
const clickTab = (b, t, s, flags, wait, find) => withLock(`${PORT}-${t.targetId}`, async () => {
  const { times, gap } = repeats(flags);
  const before = new Set(await pageIds(b)); const p = await find();
  if (!p) return null;
  for (let i = 1; i <= times; i++) {
    if (i > 1) await sleep(gap);
    try { await clickAt(b, s, p.x, p.y, i); } catch (e) { if (times > 1) e.message += `\n${i - 1} of ${times} clicks were delivered`; throw e; }
  }
  return { p, said: (times > 1 ? ` (${times} clicks, ${gap} ms apart)` : '') + await afterClick(b, t, before, wait) };
});
const pageIds = async (b) => (await b.send('Target.getTargets')).targetInfos.filter((t) => t.type === 'page').map((t) => t.targetId);
// What a click did to the set of tabs. A click that opens a tab puts the new one in front and hides the clicked one, so the clicked tab is
// brought back and the new one is named, ready to be used as <sel>.
async function afterClick(b, clicked, before, wait = 300) {
  await sleep(wait);
  const opened = (await b.send('Target.getTargets')).targetInfos.filter((t) => t.type === 'page' && !before.has(t.targetId));
  if (!opened.length) return '';
  await b.send('Target.activateTarget', { targetId: clicked.targetId });
  return `\nopened ${opened.length > 1 ? opened.length + ' tabs' : 'a tab'}: ${opened.map((t) => `${t.targetId.slice(0, 8)} ${t.url.slice(0, 100)}`).join(', ')}\nthe clicked tab ${clicked.targetId.slice(0, 8)} is back in front; use the new id as <sel> to work in the new tab`;
}

const portAnswers = () => fetch(`http://127.0.0.1:${PORT}/json/version`).then(() => true, () => false);
const viewport = (flags) => {
  const vp = flags.viewport === undefined ? null : String(flags.viewport).match(/^(\d+)x(\d+)$/);
  if (flags.viewport !== undefined && !vp) throw new Error('--viewport takes WIDTHxHEIGHT, for example 390x844');
  return vp;
};
// The flags every launch passes, here or on the browser host; the launch URL stays last.
const browserArgs = ({ profile, ext, vp, url, extra = [] }) => [`--user-data-dir=${profile}`, '--no-first-run', ...NO_KEYCHAIN, `--remote-debugging-port=${PORT}`, ...extra,
  ...(ext ? [`--load-extension=${ext}`] : []), ...(vp ? [`--window-size=${vp[1]},${vp[2]}`] : []), url || 'about:blank'];
// A browser is up only once it has taken a screenshot of its first page: the debug port answering proves nothing about the compositor,
// and a build that never answers Page.captureScreenshot would pass every other command and hang the first shot. One that fails is
// stopped and the next candidate tried; each reason is kept for the error when none works. `start(c, args)` runs one build, here or on
// the browser host, and returns { pid, gone(), stop() }; `why` is added to the error when no build comes up.
async function bringUp(tries, args, start, why) {
  const failed = [];
  for (const c of tries) {
    const b = await start(c, args);
    let reason = 'did not open the debug port';
    for (let i = 0; i < 40 && !b.gone(); i++) {
      if (await portAnswers()) {
        reason = null;
        try { return { pid: b.pid, product: await firstShot(args.at(-1), c.bin, b.gone) }; } catch (e) { reason = e.message; }
        break;
      }
      await sleep(250);
    }
    await b.stop();
    failed.push(`${c.bin}: ${reason}`);
    if (c !== tries[tries.length - 1]) console.error(`bp: ${failed[failed.length - 1]}; trying the next Chromium`);
  }
  throw new Error(`no Chromium came up able to take a screenshot:\n  ${failed.join('\n  ')}\nSet BP_CHROME=<path> to another build (a branded Chrome works for shots that need no extension)${why}`);
}

// Is the browser host's debug port free for this Mac? Throws HostError 4 when another browser holds it, or this Mac's own earlier session.
// A session file this port still has names that session's directory, where its mark is; without one it is the directory of this Mac's id.
async function needFreeHostPort(host) {
  const s = readSession(PORT);
  const owner = await portOwner(host, PORT, s?.host === host ? s.dir : paths(PORT).dir);
  if (owner === 'mine') throw new HostError(`an earlier session of this Mac is still running on browser host ${host} at :${PORT}: bp kill ends it, then run the command again`, 4, 'own-session');
  if (owner === 'other') throw new HostError(`port ${PORT} is taken on browser host ${host} by a browser this Mac did not start, and bp never touches it: pick another BP_PORT, then run the command again`, 4, 'port-taken');
}

// A remote session, the design's steps in order: the shared connection, the host check, the two paths, Chromium under caffeinate on the
// host (its builds newest first, or BP_CHROME as a path there), the first screenshot through the forward, then the session file. A
// launch that fails, or is stopped by a signal, leaves nothing behind: once the port check has passed, no browser of this Mac was on the
// port before, so whatever is there now is this launch's and is stopped by its mark, with the session's directory, before the
// connection this launch opened is closed.
// Where the profile of a browser on the host is. A relative --profile (or BP_PROFILE) lives in the session directory there and goes with
// it at bp kill, so a throwaway run leaves nothing; an absolute path, or one under ~/ (the host's home), persists; with none it is the
// default, which persists too. A relative path may not climb out of the session directory or take a name bp uses in it.
function hostProfile(given, dir) {
  if (!given) return paths(PORT).profile;
  if (given.startsWith('/') || given.startsWith('~/')) return given;
  // A trailing slash is dropped first, so `./` or `a/../` (the session directory itself) is refused like `.`.
  const rel = path.posix.normalize(given).replace(/\/+$/, '');
  if (rel === '' || rel === '.' || rel === '..' || rel.startsWith('../') || ['owner', 'ext', 'uploads', 'start.log'].includes(rel.split('/')[0])) throw new Error(`--profile ${JSON.stringify(given)} cannot be used with a browser host: a relative profile lives in the session's directory there, so it may not be that directory itself, climb out of it ("..") or be named owner, ext, uploads or start.log. Give another name, or an absolute path or one under ~/ for a profile that stays on the browser host`);
  return `${dir}/${rel}`;
}

// The whole launch holds the port's lock, so no other bp command opens or ends this port's connection while the launch builds it.
async function launchRemote(host, url, flags, ext, headless = false) { needPort(); return withLock(PORT, () => launchRemoteLocked(host, url, flags, ext, headless)); }
async function launchRemoteLocked(host, url, flags, ext, headless) {
  // A port that answers here is someone's browser, unless this port's own connection is open: then it may be this Mac's earlier session
  // on the host, answering through its forward, which the host check below names.
  if (await portAnswers() && (await ssh(['-O', 'check', '-o', `ControlPath=${paths(PORT).control}`, host], { timeout: 5000 })).code !== 0) throw new Error(`a browser is already on :${PORT}; it is not yours to reuse, pick a free BP_PORT`);
  const vp = viewport(flags);
  const dir = paths(PORT).dir; const profile = hostProfile(flags.profile || process.env.BP_PROFILE, dir);
  const before = readSession(PORT)?.pane;  // an earlier session of this port, never killed, may have marked another pane
  await endStrays(host, PORT);  // masters of an earlier race that nothing else ends
  let opened = await openMaster(host, PORT, { keep: true }); let checked = false; let undone = null;
  const undo = () => (undone ??= (async () => {
    if (checked) await stopRemote(host, PORT, dir, { last: true }).catch(() => {});
    if (opened) await closeMaster(host, PORT, { last: true });
  })());
  const settled = beforeClose(undo);
  try {
    const facts = await checkHost(host, PORT);
    await needFreeHostPort(host);
    await needProfile(host, PORT, profile);
    checked = true;
    // A connection found open with no session of this Mac behind it (the port is free there) may be one that ends by itself when idle,
    // or one that still carries a dead session's two paths. The session gets a connection of its own.
    if (!opened) { await closeMaster(host, PORT); opened = await openMaster(host, PORT, { keep: true }); }
    const socks = await openPaths(host, PORT);
    // The extension is copied into the session's directory on the host. stopRemote removes that directory when a build fails, so every
    // build after the first gets a fresh copy.
    const extOnHost = ext ? await copyTo(host, PORT, ext, `${dir}/ext`) : null; let first = true;
    const tries = process.env.BP_CHROME ? [{ bin: process.env.BP_CHROME }] : facts.chromium.map((v) => ({ bin: `~/Library/Caches/ms-playwright/${v}/chrome-mac-${facts.arch}/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing` }));
    const start = async (c, args) => {
      if (ext && !first) await copyTo(host, PORT, ext, `${dir}/ext`);
      first = false;
      return { pid: await startRemote(host, PORT, dir, { bin: c.bin, args }), gone: () => false, stop: () => stopRemote(host, PORT, dir) };
    };
    const args = browserArgs({ profile, ext: extOnHost, vp, url, extra: [`--proxy-server=socks5://127.0.0.1:${socks}`, '--proxy-bypass-list=<-loopback>'] });
    if (headless) args.splice(-1, 0, '--headless=new');  // the url is last, as in the local launch
    const up = await bringUp(tries, args, start, ` (a path on browser host ${host})\nOn browser host ${host}, a locked screen or a closed lid can cause this: unlock it and keep the lid open, then run the command again`);
    // The browser's proxy is this listener on the host: a connection that lost it (ended by something else) would show every page as an error while DevTools still answers.
    const listening = await remote(host, PORT, `nc -z 127.0.0.1 ${socks}`, { timeout: 15000 });
    if (listening.code !== 0) throw new HostError(`browser host ${host} has no SOCKS path listening on port ${socks}, so every page of the new browser would fail to load\nrun bp kill, then bp launch again`, 4, 'unreachable');
    const session = { host, port: PORT, control: paths(PORT).control, socks, dir, profile, pid: up.pid };
    writeSession(PORT, session);
    // From here the browser and its connection are the session's, for bp kill to end.
    settled(); keepMaster(PORT);
    const pane = tellCompose('--mark', host);
    if (pane) writeSession(PORT, { ...session, pane });
    if (before && before !== pane) unmark(before);
    console.log(`up on :${PORT} pid ${up.pid} profile ${profile}${ext ? ' ext ' + extOnHost : ''} browser ${up.product} host ${host}`);
  } catch (e) {
    await undo(); settled();
    throw e;
  }
}

const cmds = {
  async launch([url], flags) {
    const ext = flags.ext || process.env.BP_EXT;
    // An extension is an unpacked directory on this Mac. Anything else fails here, before any ssh runs or any browser starts: Chromium
    // would start without it and say nothing, and a copy to the browser host would fail half way.
    if (ext !== undefined) {
      let st = null; try { st = statSync(String(ext)); } catch {}
      if (!st?.isDirectory()) throw new Error(`--ext (or BP_EXT) ${JSON.stringify(String(ext))} is not a directory on this Mac${st ? '' : ' (nothing is there)'}: give the directory of the unpacked extension`);
    }
    const headless = !!(flags.headless || process.env.BP_HEADLESS === '1');
    // A headless browser takes no focus, so it gains nothing from the browser host and runs here, unless local_runs is deny: then nothing
    // runs on this Mac, so a launch (headless too) goes to the browser host, and waits for it while it does not answer.
    const deny = localRuns() === 'deny';
    const host = headless && !deny ? '' : hostName();
    if (deny && !host) throw new HostError('local_runs is deny, so no browser may open on this Mac, and no browser host is set\nset one with compose browser <machine> (or browser_host in the project or workspace), or ask the product owner to allow local runs', 4, 'local-denied');
    if (host) return deny ? waitingOn(host, () => launchRemote(host, url, flags, ext, headless)) : launchRemote(host, url, flags, ext, headless);
    needPort();
    // A browser host session still on this port would send later commands (upload copies files to the host) to the wrong browser.
    if (existsSync(paths(PORT).session)) throw new Error(`port ${PORT} still has a browser host session (its session file is ${paths(PORT).session}), so a browser on this Mac cannot use it: run bp kill first, then bp launch again`);
    const profile = flags.profile || process.env.BP_PROFILE || paths(PORT).local;
    const tries = candidates({ headless, ext });
    if (!tries.length || !existsSync(tries[0].bin)) throw new Error(`Chromium not found at ${tries[0]?.bin || `${pwDir()}/chromium-*`}; set BP_CHROME. Chrome 154+ ignores --load-extension, use Playwright's build.`);
    needPort();
    if (await portAnswers()) throw new Error(`a browser is already on :${PORT}; it is not yours to reuse, pick a free BP_PORT`);
    const vp = viewport(flags);
    const start = (c, args) => {
      const child = spawn(c.bin, headless && !c.shell ? [...args.slice(0, -1), '--headless=new', args.at(-1)] : args, { detached: true, stdio: 'ignore' }); child.unref();
      let gone = false; const exited = new Promise((r) => child.once('exit', () => { gone = true; r(); }));
      return { pid: child.pid, gone: () => gone, stop: () => stopBrowser(child, exited) };
    };
    const up = await bringUp(tries, browserArgs({ profile, ext, vp, url }), start, '');
    console.log(`up on :${PORT} pid ${up.pid} profile ${profile}${ext ? ' ext ' + ext : ''} browser ${up.product}`);
  },
  async list() { const b = await connect(); const { targetInfos } = await b.send('Target.getTargets'); for (const t of targetInfos) console.log(t.type.padEnd(14), t.targetId.slice(0, 8), t.url.slice(0, 100), t.title ? '| ' + t.title.slice(0, 50) : ''); b.close(); },
  async open([url], flags) { const b = await connect(); const { targetId } = await b.send('Target.createTarget', { url }); await sleep(Number(flags.wait || 5000)); if (flags.out) { const { sessionId } = await b.send('Target.attachToTarget', { targetId, flatten: true }); console.log('shot', await shot(b, sessionId, flags.out)); } console.log('target', targetId.slice(0, 8)); b.close(); },
  async snap([sel], flags) { const b = await connect(); const { s } = await target(b, sel); const v = await snapPage(b, s, flags.host); console.log(v.url.slice(0, 100), '|', v.title.slice(0, 50), '| viewport', v.vw + 'x' + v.vh, '|', v.n, 'interactive'); printEls(v.els); if (flags.out) console.log('shot', await shot(b, s, flags.out)); b.close(); },
  async hosts([sel], flags) { const b = await connect(); const { t, s } = await target(b, sel); const hs = await hostsPage(b, s, Number(flags.min || 20)); console.log(t.url.slice(0, 100), '|', hs.length, 'shadow hosts'); for (const h of hs) { console.log(`\n=== host ${h.i} ${h.host} @${h.box}\n--- text ---\n${h.text}\n--- controls ---`); printEls(h.els.map((e, i) => ({ i, ...e }))); } if (flags.out) console.log('shot', await shot(b, s, flags.out)); b.close(); },
  async text([sel], flags) { const b = await connect(); const { s } = await target(b, sel); console.log(await evalIn(b, s, `document.body.innerText.split('\\n').map(s=>s.trim()).filter(s=>s.length>1&&s.length<${flags.max || 200}).slice(0,${flags.lines || 80}).join('\\n')`)); b.close(); },
  async click([sel, x, y], flags) { repeats(flags); const b = await connect(); const { t, s } = await target(b, sel); const r = await clickTab(b, t, s, flags, 300, () => ({ x: +x, y: +y })); console.log('clicked', x, y + r.said); b.close(); },
  async clicktext([sel, text], flags) {
    repeats(flags); const b = await connect(); const { t, s } = await target(b, sel);
    const wait = Number(flags.wait || 500); const r = await clickTab(b, t, s, flags, wait, () => findTextAt(b, s, text));
    if (!r) { console.log('not found'); await sleep(wait); b.close(); return; }
    console.log('clicked', r.p.text, 'at', r.p.x + ',' + r.p.y + r.said); b.close();
  },
  async type([sel, text], flags) {
    const b = await connect(); const { s } = await target(b, sel);
    // insertText goes to whatever has focus, so focus the target first. Searches open shadow roots too.
    if (flags.selector) { const found = await evalIn(b, s, `(() => { const find = (r) => r.querySelector(${JSON.stringify(flags.selector)}) || [...r.querySelectorAll('*')].filter((e) => e.shadowRoot).map((e) => find(e.shadowRoot)).find(Boolean); const e = find(document); if (e) e.focus(); return !!e; })()`); if (!found) throw new Error(`no element matching "${flags.selector}"`); }
    await b.send('Input.insertText', { text }, s); console.log('typed', JSON.stringify(text)); b.close();
  },
  async key([sel, key]) {
    // A key only triggers its default action (Enter/Space activating a button, Enter submitting a form) when the event carries `text`.
    const keys = { Enter: [13, 'Enter', '\r'], ' ': [32, 'Space', ' '], Space: [32, 'Space', ' '], Escape: [27, 'Escape'], Tab: [9, 'Tab'], Backspace: [8, 'Backspace'],
      ArrowUp: [38, 'ArrowUp'], ArrowDown: [40, 'ArrowDown'], ArrowLeft: [37, 'ArrowLeft'], ArrowRight: [39, 'ArrowRight'] };
    const [vk, code, text] = keys[key] || [0, key];
    const k = key === 'Space' ? ' ' : key;
    const b = await connect(); const { s } = await target(b, sel);
    await b.send('Input.dispatchKeyEvent', { type: text ? 'keyDown' : 'rawKeyDown', key: k, code, windowsVirtualKeyCode: vk, ...(text && { text, unmodifiedText: text }) }, s);
    await b.send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk }, s);
    console.log('key', key); b.close();
  },
  async scroll([sel, dy]) { const b = await connect(); const { s } = await target(b, sel); await b.send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: 400, y: 400, deltaX: 0, deltaY: +dy }, s); console.log('scrolled', dy); b.close(); },
  async eval([sel, expr], flags) { const b = await connect(); const { s } = await target(b, sel); if (flags.closed) await exposeClosed(b, s); const v = await evalIn(b, s, expr); console.log(typeof v === 'string' ? v : JSON.stringify(v, null, 1)); b.close(); },
  // With a browser host the browser reads files there, so the file is copied into the session's directory first and the input gets the copy.
  async upload([sel, file], flags) {
    // One regular file (a link to one is fine), checked before the browser or the host is touched: a directory, or a path with no name
    // of its own such as `/`, would be copied whole to the browser host.
    if (!file) throw new Error('usage: bp upload <sel> <file> [--selector css]');
    let f = path.resolve(file);
    let st = null; try { st = statSync(f); } catch {}
    if (!path.basename(f) || !st?.isFile()) throw new Error(`bp upload takes one regular file: ${f} ${!st ? 'does not exist' : st.isDirectory() ? 'is a directory' : 'is not a regular file'}`);
    const b = await connect(); const { s } = await target(b, sel);
    const { root } = await b.send('DOM.getDocument', { depth: -1, pierce: true }, s); const { nodeId } = await b.send('DOM.querySelector', { nodeId: root.nodeId, selector: flags.selector || 'input[type=file]' }, s); if (!nodeId) throw new Error('no file input');
    if (existsSync(paths(PORT).session)) {
      let s;
      try { s = loadSession(PORT); } catch (e) { b.close(); throw lostSession(hostName() || 'the browser host', PORT, e.message); }
      try { f = await copyTo(s.host, PORT, f, `${s.dir}/uploads`); } catch (e) { b.close(); throw e; }
    }
    await b.send('DOM.setFileInputFiles', { files: [f], nodeId }, s); console.log('file set'); b.close();
  },
  async shot([sel, out]) { const b = await connect(); const { s } = await target(b, sel); console.log('shot', await shot(b, s, out)); b.close(); },
  async reload([sel], flags) { const b = await connect(); const { s } = await target(b, sel); await b.send('Page.reload', {}, s); await sleep(Number(flags.wait || 5000)); console.log('reloaded'); b.close(); },
  async form([sel]) { const b = await connect(); const { s } = await target(b, sel); console.log(await evalIn(b, s, `(${formText})(document)`)); b.close(); },
  async cookies([sel, action], flags) { const b = await connect(); const { s } = await target(b, sel, { front: false }); const urls = (flags.urls || '').split(',').filter(Boolean); const { cookies } = await b.send('Network.getCookies', urls.length ? { urls } : {}, s); if (action === 'clear') { for (const c of cookies) await b.send('Network.deleteCookies', { name: c.name, domain: c.domain }, s); console.log('cleared', cookies.length); } else console.log(cookies.map((c) => c.name + '@' + c.domain + (c.httpOnly ? '(httpOnly)' : '')).join('\n')); b.close(); },
  // Watches every page tab that matches, including tabs opened later, with no Target.activateTarget: it must not fight the person
  // working in the browser. A tab is captured on its own (a hidden tab may never answer, so it is skipped while it is still waiting).
  async record([sel, dir], flags) {
    mkdirSync(dir, { recursive: true }); let b = await connect(); const last = new Map(); const busy = new Set(); let n = lastFrame(dir); const skip = flags.exclude ? new RegExp(flags.exclude) : null;
    console.log('recording', sel, '→', dir, '(Ctrl-C to stop)');
    const frame = async (t) => {
      let sessionId;
      try {
        ({ sessionId } = await b.send('Target.attachToTarget', { targetId: t.targetId, flatten: true }));
        const data = await capture(b, sessionId, Math.min(SHOT_MS(), 4000)); const h = createHash('md5').update(data).digest('hex').slice(0, 10);
        if (h === last.get(t.targetId)) return;
        last.set(t.targetId, h); const f = String(++n).padStart(3, '0') + '.png'; writeFileSync(path.join(dir, f), Buffer.from(data, 'base64'));
        const line = recordLine(new Date(), f, t); console.log(line); appendFileSync(path.join(dir, 'index.md'), line + '\n');
      } catch {} finally { if (sessionId) await b.send('Target.detachFromTarget', { sessionId }).catch(() => {}); busy.delete(t.targetId); }
    };
    for (;;) {
      try { const { targetInfos } = await b.send('Target.getTargets'); for (const t of recordTabs(targetInfos, sel, skip)) if (!busy.has(t.targetId)) { busy.add(t.targetId); frame(t); } } catch (e) {
        // The browser is gone: follow a new one that answers on the port, else end, so a record nobody stopped never outlives the browser it
        // watched. It never reopens the shared connection (`again: false`): that belongs to the bp launch or kill that is changing it.
        if (e.closed || !(await fetch(`http://127.0.0.1:${PORT}/json/version`, { signal: AbortSignal.timeout(5000) }).then(() => true, () => false))) {
          try { b = await connect({ again: false }); continue; } catch { console.error(`error: the browser on :${PORT} is gone and no new one answers there; recording ended after ${n} frames`); process.exit(1); }
        }
      }
      await sleep(Number(flags.interval || 2000));
    }
  },
  async close([sel]) { const b = await connect(); const { t } = await target(b, sel, { front: false }); await b.send('Target.closeTarget', { targetId: t.targetId }); console.log('closed', t.url.slice(0, 80)); b.close(); },
  async goal([url, ...goals], flags) {
    needPort();
    // Run compose's jev (../../jev) against THIS bp Chromium: browser-harness attaches via BU_CDP_URL, jev picks actions with Jev through OpenRouter.
    const jev = process.env.JEV_DIR || path.resolve(import.meta.dirname, '../../jev');
    if (!goals.length) throw new Error('usage: bp goal <url> "<goal>" ["<goal 2>" ...]');
    // jev attaches by itself, so a browser host session's lost connection is reopened here first, or reported as lost (exit 4).
    if (existsSync(paths(PORT).session)) (await connect()).close();
    const envFile = `${process.env.HOME}/.compose/.env`;
    // jev's runner prints a line per step, then why it stopped and a JEV_RESULT line, and exits 0 only when the goal is done.
    const args = ['run', '--quiet', ...(existsSync(envFile) ? ['--env-file', envFile] : []), 'python', '-m', 'jev_ultrafast', '--progress',
      ...(flags.secrets ? ['--secrets', flags.secrets] : []), '--', url, ...goals];
    // Keys for the jev child come from the compose config dir ($COMPOSE_CONFIG's dir, else ~/.compose): the active workspace's
    // OpenRouter key, else default's, which both Jev and the text helper bill to. Missing or unreadable config/auth: run as today, no keys.
    const cfgDir = process.env.COMPOSE_CONFIG ? path.dirname(process.env.COMPOSE_CONFIG) : `${process.env.HOME}/.compose`;
    const keys = {};
    try {
      const ws = JSON.parse(readFileSync(path.join(cfgDir, 'config.json'), 'utf8')).workspace || 'default';
      const a = JSON.parse(readFileSync(path.join(cfgDir, 'auth.json'), 'utf8'));
      const or = a.workspaces?.[ws]?.openrouter ?? a.workspaces?.default?.openrouter;
      if (or) keys.OPENROUTER_API_KEY = keys.TEXT_MODEL_API_KEY = or;
    } catch {}
    // A caller's BU_NAME stays (a verify stage ends the daemons by its name); bp<port> otherwise.
    const env = { ...process.env, ...keys, BU_CDP_URL: `http://127.0.0.1:${PORT}`, BU_NAME: process.env.BU_NAME || `bp${PORT}` };
    console.log(`jev → ${url} on :${PORT} | goals: ${goals.join(' | ')}`);
    // goal's exit code is jev's, so a script or an e2e driver can tell a reached goal from a failed or blocked one.
    await new Promise((resolve) => {
      const c = spawn('uv', args, { cwd: jev, env, stdio: 'inherit' });
      c.on('error', (e) => { console.error('jev did not start:', e.message); process.exitCode = 1; resolve(); });
      c.on('exit', (code, signal) => { if (code || signal) { console.error('jev exited', code ?? signal); process.exitCode = code || 1; } resolve(); });
    });
  },
  // The browser host's state, one fact per line, for compose and people to check before a hand test. Works without BP_PORT (no port line
  // then, and a connection of its own). A connection it opened is closed again; one a session holds is left alone. With --install, a host
  // with no Chromium gets this Mac's newest Playwright Chromium version, and is checked again. BP_HOST_TIMEOUT (ms) is how long all of
  // it may take (default 45000, and 870000 with --install): after that it ends with exit 4 `unreachable` and its connection closed.
  async host(_, flags) {
    const host = hostName();
    if (!host) { console.log('no browser host: bp runs its browser on this Mac. Set one with compose browser <machine>, or BP_HOST=<machine> for one command'); return; }
    // A BP_PORT that is set must be a real port; an empty or unset one means "no port line".
    if (PORT) needPort();
    const port = PORT || `host-${process.pid}`;
    // The whole check has a time limit of its own, so a caller with a limit (compose, the doctor) never has to kill bp in the middle of
    // it and leave its connection behind.
    await within(Number(process.env.BP_HOST_TIMEOUT) || (flags.install ? 870000 : 45000), host, async () => {
      const opened = await openMaster(host, port);
      try {
        let f;
        try { f = await checkHost(host, port); } catch (e) {
          if (!flags.install || e.reason !== 'no-chromium') throw e;
          console.log(`installed ${await install(host, port)} on browser host ${host}`);
          f = await checkHost(host, port);
        }
        // This Mac's own live session on the port is no fault of the host: a health check says so and still ends ok. (launch refuses it.)
        let portLine = [];
        if (port === PORT) {
          try { await needFreeHostPort(host); portLine = [`port ${PORT} free`]; } catch (e) {
            if (e.reason !== 'own-session') throw e;
            portLine = [`port ${PORT} in use by this Mac's own session (bp kill ends it)`];
          }
        }
        console.log([`host ${host}`, `user ${f.user}`, 'desktop yes', `chromium ${f.chromium.join(' ')}`, ...portLine, 'ok'].join('\n'));
      } finally { if (opened) await closeMaster(host, port); }
    });
  },
  // A browser on this Mac with no session file is the whole story (a --headless launch, or no browser host), so the host is not asked
  // then. The host is asked when the port has a session file, or when nothing here matched (a session whose file is gone), and its
  // browser is ended by its owner mark, never by a pattern there. A browser on this Mac on the same port goes in the same run.
  async kill() {
    needPort();
    const pattern = `remote-debugging-port=${PORT}( |$)`;
    const localUp = () => spawnSync('pgrep', ['-f', pattern]).status === 0;
    const killLocal = () => { spawnSync('pkill', ['-f', pattern]); console.log('killed Chromium on', PORT); };
    const hasFile = existsSync(paths(PORT).session);
    if (!hasFile && localUp()) return killLocal();
    // The host and the directory a session file names are used only when the file is one bp can trust (readSession); otherwise the
    // setting and this Mac's id decide, as with no session file. A setting bp cannot read still fails loudly, after the browser on this
    // Mac is ended.
    const s = readSession(PORT);
    let host;
    try { host = s?.host || hostName(); } catch (e) { if (localUp()) killLocal(); throw e; }
    if (!host) { dropSession(PORT); return killLocal(); }
    let r;
    try {
      await openMaster(host, PORT);
      r = await stopRemote(host, PORT, s?.dir || paths(PORT).dir);
    } catch (e) {
      // An approval the product owner has not given yet: the session file stays, so the next kill still knows the host and the session.
      if (e.exitCode === 3) {
        if (localUp()) killLocal();
        throw hasFile ? new HostError(`${e.message}\nthe session on this Mac is kept: run bp kill again once the link is opened`, 3, e.reason) : e;
      }
      await closeMaster(host, PORT, { strays: true }); dropSession(PORT); unmark(s?.pane);
      if (localUp()) killLocal();
      const left = hasFile ? `the session file on this Mac is removed, but the browser of this session may still be running on ${host}: run bp kill again once the host answers`
        : `this Mac has no session file for port ${PORT}, and bp could not ask ${host} whether an earlier session left a browser there: run bp kill again once the host answers`;
      throw new HostError(`${e.message}\n${left}`, e.exitCode || 4, e.reason || 'unreachable');
    }
    await closeMaster(host, PORT, { strays: true }); dropSession(PORT); unmark(s?.pane);
    console.log(r === 'stopped' ? `killed Chromium on ${PORT} at browser host ${host}` : `no browser of this session on ${PORT} at browser host ${host}`);
    if (localUp()) killLocal();
  },
  async help() { console.log(`bp - drive Chromium over CDP. Env: BP_PORT (required, a port from 1 to 65535 only you use), BP_HOST (the browser host, a Mac that shows the browser over ssh; overrides browser_host in ~/.compose/config.json, empty for none), BP_LOCAL_RUNS (deny: no browser opens on this Mac, a --headless launch goes to the browser host too and waits for it while it does not answer, BP_HOST_WAIT seconds, default 300; overrides local_runs in config.json), BP_EXT, BP_PROFILE, BP_CHROME, BP_SHOT_TIMEOUT (ms a screenshot may take, and launch may wait for its first one, default 15000), BP_CDP_TIMEOUT (ms any other call may take, default 30000).
  launch [url] [--profile <dir>] [--headless] [--viewport WxH] [--ext <dir>]   start Chromium with its debug port on (--headless or BP_HEADLESS=1: no window; --viewport 390x844: window size, for mobile shots; refuses a port that already has a browser; --ext and BP_EXT must be a directory on this Mac; with a browser host and no --headless it opens there, --ext is copied there from this Mac, and the line ends with host <name>.
                                               --profile is then a path on the browser host: a relative one lives in the session's directory there and is removed by bp kill,
                                               an absolute one or one under ~/ stays, and with none the default /tmp/bp-profile-<id>-<port> stays too.
                                               A launch on this Mac refuses a port that still has a browser host session: bp kill first)
  list                                         targets (pages, workers, iframes); page ids are the <sel> below
  open <url> [--wait ms] [--out shot.png]      new tab
  snap <sel> [--host <css>] [--out png]        interactive elements + coords (walks open and closed shadow roots and iframes, cross-site ones too); --host limits to one shadow root
  hosts <sel> [--min n] [--out png]            text + controls of every shadow root, closed ones too
  text <sel> [--lines n]                       page text
  form <sel>                                   every form field and whether it is filled (no values)
  click <sel> <x> <y> [--times n] [--gap ms] | clicktext <sel> <regex> [--times n] [--gap ms] (finds the label in any shadow root or iframe; both click with a real mouse press; --times 2 sends a double click) | type <sel> <text> [--selector css] | key <sel> <Enter|Space|Escape|Tab|Arrow*> | scroll <sel> <dy>
  eval <sel> <js> [--closed]                   run JS in the page, prints the value (--closed: globalThis.__bpClosed maps each shadow host, closed ones too, to its root)
  upload <sel> <file> [--selector css]         set a file input to one regular file (with a browser host the file is copied there first)
  shot <sel> <out.png> | reload <sel> [--wait ms] | close <sel>
  cookies <sel> [clear] [--urls a,b]           list or clear cookies (logs the user out of that site)
  record <url-substr> <dir> [--interval ms] [--exclude regex]   screenshot on every change of every matching tab, tabs opened later too, none brought to the front; index.md names the tab and its url
  goal <url> "<goal>" ["<goal 2>"...] [--secrets '{"Password":"$E2E_PASSWORD"}']   run compose's jev against this Chromium toward a goal;
                                               say where to stop in the goal. jev types each secret field from that env var itself.
                                               Ends with a JEV_RESULT line; exits non-zero unless the goal is done (keeps a set BU_NAME)
  kill                                         stop the Chromium on this port (on the browser host: only the one this Mac started for this port)
  host [--install]                             check the browser host over ssh: user, desktop, Chromium builds, port (--install: put Playwright's Chromium there); exit 3 = ask the product owner to open
                                               the approval link, exit 4 = it cannot be used (ask them what to do); the last stderr line is reason: <code>.
                                               BP_HOST_TIMEOUT: ms the whole check may take (default 45000, and 870000 with --install), then exit 4 with its connection closed.
                                               This Mac's own live session on BP_PORT is reported on the port line and still ends ok
A browser host (BP_HOST, or browser_host set by compose browser, per workspace or project) changes only where launch runs the browser: a headed launch opens it on
that Mac, every other command talks to 127.0.0.1:BP_PORT through an ssh forward as before, and a lost connection is reopened once
(exit 4 with reason: lost when it cannot be: bp kill, then bp launch).
A command that works in a tab brings it to the front first, and a click that opens a tab names it and brings the clicked tab back.
<sel> is a target id prefix or a URL substring.`); },
};
const [cmd = 'help', ...rest] = process.argv.slice(2);
const flags = {}; const args = [];
const SWITCHES = new Set(['headless', 'closed', 'install', 'help']);  // take no value: `launch --headless <url>` must not read the url as the flag's value
for (let i = 0; i < rest.length; i++) { if (rest[i].startsWith('--')) { const k = rest[i].slice(2); flags[k] = !SWITCHES.has(k) && rest[i + 1] && !rest[i + 1].startsWith('--') ? rest[++i] : true; } else args.push(rest[i]); }
if (['--help', '-h'].includes(cmd) || flags.help || args.includes('-h')) { await cmds.help(); process.exit(0); }
if (!cmds[cmd]) { console.error('unknown command', cmd); await cmds.help(); process.exit(2); }
// A browser host error carries its own exit code (3 approval, 4 cannot be used) and a reason code, printed last for compose to read.
// A command that fails while bp is being stopped by a signal says nothing more: the signal's handler closes what bp opened and exits.
try { await cmds[cmd](args, flags); } catch (e) { if (stopping()) await new Promise(() => {}); console.error('error:', e.message); if (e.reason) console.error('reason:', e.reason); process.exit(e.exitCode || 1); }
