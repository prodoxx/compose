#!/usr/bin/env node
// A stand-in for ssh: the "remote" side is this machine, under another HOME, so bp's remote code can be tested with no second Mac.
// It reads ssh's own options (-o Key=Value, -S, -O, -L, -R, -f, -N, ...), then the host, then the command, which it runs as
// `/bin/sh -c <command>` in FAKE_SSH_HOME with the caller's environment otherwise kept (so a fake Chromium's FAKE_* settings reach it),
// plus FAKE_SSH_PID, this process's pid, so a stub on the host can cut the connection that carries it (kill -9 "$FAKE_SSH_PID").
// Env:
//   FAKE_SSH_HOME=<dir>    HOME and working directory of the remote command;
//   FAKE_SSH_PATH=<dir>    put first on the remote command's PATH, for stubs such as `stat` or `caffeinate`;
//   FAKE_SSH_MODE=ok|check|down
//                          ok (default): connections work;
//                          check: a connection that does not go through an open master prints Tailscale's two approval lines on stderr
//                            and waits until killed (one through an open master runs, it is already logged in);
//                          down: every connection prints `ssh: connect to host <host> port 22: Operation timed out` and exits 255,
//                            and every -O request but `exit` fails as if the master were gone;
//   FAKE_SSH_LOG=<file>    every invocation is appended there as a json line {"pid": <this process>, "argv": [...]};
//   FAKE_SSH_SOCKS=<port>  what `-O forward -R 0` prints, the port the host picked (default 50123);
//   FAKE_SSH_SOCKS_TAKEN=1 `-O forward -R <n>` with a number other than 0 fails, as when that port is taken on the host;
//   FAKE_SSH_ON_FORWARD=<sh> run with /bin/sh -c, and waited for, when `-O forward -L ...` succeeds. In the fake world the browser listens
//                          on this machine, so a test makes "the forward is back" mean "the browser answers again" with it.
// The master: `-fN` with `-o ControlMaster=yes` writes the ControlPath as a plain file and exits 0 (a real one goes to the background).
// `-O check` exits 0 when that file exists, `-O exit` removes it, `-O forward -L ...` exits 0; each fails with 255 when there is no file.
// A control file whose content is `dead` is a socket left by a master that was killed: every -O request fails with 255 and leaves it,
// and a new `-fN` with ControlMaster=yes, like real ssh, says "already exists, disabling multiplexing", exits 0 and writes no master
// (a real one would go on as a plain connection in the background that -O exit can never end; this one ends at once).
// A control file whose content is `stuck` is a master whose connection carries nothing any more (the Mac slept, the network changed):
// -O requests work, and a command through it never returns and keeps the caller's output pipes open for 15 s after this process is
// killed (a real shared connection holds them itself). One whose content is `slow` is a master that does not answer at all:
// every -O request waits until killed.
//   FAKE_SSH_MODE=check-split is `check` with the link cut in two writes, 300 ms apart, as a pipe may deliver it;
//   FAKE_SSH_MODE=nokey makes every connection that logs in fail with ssh's "Host key verification failed.";
//   FAKE_SSH_FORWARD_TAKEN=1 makes `-O forward -L ...` fail, as when the port is held on this Mac.
import { spawn, spawnSync } from 'node:child_process';
import { appendFileSync, writeFileSync, existsSync, rmSync, readFileSync } from 'node:fs';

const argv = process.argv.slice(2);
if (process.env.FAKE_SSH_LOG) appendFileSync(process.env.FAKE_SSH_LOG, JSON.stringify({ pid: process.pid, argv }) + '\n');
const mode = process.env.FAKE_SSH_MODE || 'ok';

// ssh's options that take a value, as in its getopt string.
const WITH_VALUE = new Set('BbcDEeFIiJLlmOopQRSWw');
const opts = {}; const flags = new Set(); const forwards = { L: [], R: [] }; let request; let i = 0;
for (; i < argv.length; i++) {
  const a = argv[i];
  if (a === '--') { i++; break; }
  if (!a.startsWith('-') || a === '-') break;
  for (let j = 1; j < a.length; j++) {
    const f = a[j];
    if (!WITH_VALUE.has(f)) { flags.add(f); continue; }
    const v = a.slice(j + 1) || argv[++i];
    if (f === 'o') { const [, k, val] = v.match(/^([^=\s]+)[=\s]+(.*)$/) || [, v, '']; opts[k.toLowerCase()] = val; }
    else if (f === 'S') opts.controlpath = v;
    else if (f === 'O') request = v;
    else if (f === 'L' || f === 'R') forwards[f].push(v);
    break;
  }
}
const host = argv[i]; const command = argv.slice(i + 1).join(' ');
const control = opts.controlpath;
const socket = !!control && existsSync(control);
const content = socket ? readFileSync(control, 'utf8') : '';
const master = socket && content !== 'dead';
const hang = () => setInterval(() => {}, 1 << 30);
const fail = (msg) => { process.stderr.write(msg + '\n'); process.exit(255); };

if (request && content === 'slow') hang();
else if (request) {
  if (socket && !master) fail(`Control socket connect(${control}): Connection refused`);
  if (request === 'exit') { if (!master) fail(`Control socket connect(${control}): No such file or directory`); rmSync(control); process.stderr.write('Exit request sent.\n'); process.exit(0); }
  if (mode === 'down' || !master) fail(`Control socket connect(${control}): No such file or directory`);
  if (request === 'check') { process.stderr.write(`Master running (pid=${process.pid})\n`); process.exit(0); }
  if (request === 'forward') {
    if (forwards.L.length && process.env.FAKE_SSH_FORWARD_TAKEN === '1') fail(`mux_client_forward: forwarding request failed: Port forwarding failed`);
    if (forwards.L.length && process.env.FAKE_SSH_ON_FORWARD) spawnSync('/bin/sh', ['-c', process.env.FAKE_SSH_ON_FORWARD], { stdio: 'ignore' });
    for (const r of forwards.R) {
      if (r === '0') console.log(process.env.FAKE_SSH_SOCKS || '50123');
      else if (/^\d+$/.test(r) && process.env.FAKE_SSH_SOCKS_TAKEN === '1') fail(`mux_client_forward: forwarding request failed: remote port forwarding failed for listen port ${r}`);
    }
  }
  process.exit(0);
}

if (request) { /* answered above, or waiting */ }
else if (mode === 'down') fail(`ssh: connect to host ${host} port 22: Operation timed out`);
else if (mode === 'nokey' && !master) fail('No ED25519 host key is known for ' + host + ' and you have requested strict checking.\nHost key verification failed.');
else if (mode === 'check' && !master) {
  process.stderr.write('# Tailscale SSH requires an additional check.\n# To authenticate, visit: https://login.tailscale.com/a/fake0123456789\n');
  hang();
} else if (mode === 'check-split' && !master) {
  process.stderr.write('# Tailscale SSH requires an additional check.\n# To authenticate, visit: https://login.tailscale.com/a/fake0123');
  setTimeout(() => process.stderr.write('456789\n'), 300);
  hang();
} else if (master && content === 'stuck' && command) {
  // A real shared connection holds the caller's output pipes itself for as long as the command runs, also after the caller's ssh is killed.
  spawn('sleep', ['15'], { stdio: 'inherit', detached: true }).unref();
  hang();
} else if (opts.controlmaster === 'yes' && flags.has('f') && flags.has('N')) {
  if (socket) { process.stderr.write(`ControlSocket ${control} already exists, disabling multiplexing\n`); process.exit(0); }
  writeFileSync(control, `fake ssh master for ${host}\n`);
  process.exit(0);
} else if (!command) {
  process.exit(0);
} else {
  const home = process.env.FAKE_SSH_HOME || process.env.HOME;
  const PATH = [process.env.FAKE_SSH_PATH, process.env.PATH].filter(Boolean).join(':');
  const child = spawn('/bin/sh', ['-c', command], { cwd: home, env: { ...process.env, HOME: home, PATH, FAKE_SSH_PID: String(process.pid) }, stdio: 'inherit' });
  child.on('error', (e) => fail(`fake ssh: cannot run the command in ${home}: ${e.message}`));
  child.on('exit', (code, signal) => process.exit(signal ? 255 : code));
}
