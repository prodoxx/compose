#!/usr/bin/env node
// A stand-in for Chromium that speaks just enough CDP over a WebSocket for bp: one page target, a version, and Page.captureScreenshot,
// which it answers with a one-pixel png, or never answers when FAKE_SHOT=hang (what Chrome for Testing 149 did on macOS).
// Env: FAKE_SHOT=ok|hang, FAKE_PRODUCT, and for a reused profile:
//   FAKE_RESTORED=<n>  n restored tabs are listed before the launch URL's tab, and a capture on one always fails with -32603;
//   FAKE_WARMUP=<ms>   every capture fails with -32603 until that long after the browser started (tabs that are still loading);
//   FAKE_HANG=<list>   comma separated `Method` or `Method:type` that are never answered (an Input.dispatchMouseEvent:mousePressed);
//   FAKE_LOG=<file>    every message it receives is appended there as a json line;
//   FAKE_ARGS=<file>   the arguments it was started with are written there as a json array.
// Flags: --remote-debugging-port=<n>; the last argument that is not a flag is the launch URL.
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { appendFileSync, writeFileSync } from 'node:fs';

const port = Number(process.argv.find((a) => a.startsWith('--remote-debugging-port='))?.split('=')[1]);
const hang = process.env.FAKE_SHOT === 'hang';
const product = process.env.FAKE_PRODUCT || 'FakeChrome/1.0';
const launchUrl = process.argv.slice(2).filter((a) => !a.startsWith('--')).pop() || 'about:blank';
const restored = Number(process.env.FAKE_RESTORED || 0);
const warmup = Number(process.env.FAKE_WARMUP || 0);
const hung = (process.env.FAKE_HANG || '').split(',').filter(Boolean);
const started = Date.now();
if (process.env.FAKE_ARGS) writeFileSync(process.env.FAKE_ARGS, JSON.stringify(process.argv.slice(2)));
const pages = [...Array.from({ length: restored }, (_, i) => ({ type: 'page', targetId: `T0RESTORE${i}`, url: `http://restored.example/${i}`, title: '' })), { type: 'page', targetId: 'T0FAKE0000', url: launchUrl, title: '' }];
const targetOf = new Map();
const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';

const reply = (sock, msg) => {
  const body = Buffer.from(JSON.stringify(msg));
  const head = body.length < 126 ? Buffer.from([0x81, body.length]) : Buffer.from([0x81, 126, body.length >> 8, body.length & 255]);
  sock.write(Buffer.concat([head, body]));
};
const answer = (sock, m) => {
  if (m.method === 'Target.attachToTarget') targetOf.set(`S${m.params.targetId}`, m.params.targetId);  // one session per target, so a capture knows which tab it is on
  const result = {
    'Target.getTargets': { targetInfos: pages },
    'Target.attachToTarget': { sessionId: `S${m.params?.targetId}` },
    'Browser.getVersion': { product },
    'Page.captureScreenshot': { data: PNG },
    'DOM.getDocument': { root: { nodeId: 1 } },  // enough for bp upload to find a file input and set it
    'DOM.querySelector': { nodeId: 2 },
  }[m.method] ?? {};
  if (process.env.FAKE_LOG) appendFileSync(process.env.FAKE_LOG, JSON.stringify({ method: m.method, params: m.params }) + '\n');
  if (hung.includes(m.method) || hung.includes(`${m.method}:${m.params?.type}`)) return;
  if (m.method === 'Page.captureScreenshot') {
    if (hang) return;
    if (targetOf.get(m.sessionId)?.startsWith('T0RESTORE') || Date.now() - started < warmup) return reply(sock, { id: m.id, error: { code: -32603, message: 'Internal error' }, ...(m.sessionId && { sessionId: m.sessionId }) });
  }
  reply(sock, { id: m.id, result, ...(m.sessionId && { sessionId: m.sessionId }) });
};

const server = createServer((req, res) => res.end(req.url === '/json/version' ? JSON.stringify({ Browser: product, webSocketDebuggerUrl: `ws://127.0.0.1:${port}/devtools/browser/fake` }) : '{}'));
server.on('upgrade', (req, sock) => {
  const accept = createHash('sha1').update(req.headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
  sock.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
  let buf = Buffer.alloc(0);
  sock.on('data', (d) => {
    buf = Buffer.concat([buf, d]);
    for (;;) {  // client frames are masked text frames; a message may arrive in pieces or several at once
      if (buf.length < 2) return;
      let len = buf[1] & 127; let at = 2;
      if (len === 126) { if (buf.length < 4) return; len = buf.readUInt16BE(2); at = 4; }
      if (buf.length < at + 4 + len) return;
      const mask = buf.subarray(at, at + 4); const payload = Buffer.from(buf.subarray(at + 4, at + 4 + len)).map((b, i) => b ^ mask[i % 4]);
      const opcode = buf[0] & 15;
      buf = buf.subarray(at + 4 + len);
      if (opcode === 8) { sock.end(Buffer.from([0x88, 0])); return; }  // close: answer it, or the client waits for the handshake
      if (opcode === 1) answer(sock, JSON.parse(payload.toString()));
    }
  });
  sock.on('error', () => {});
});
server.listen(port, '127.0.0.1');
