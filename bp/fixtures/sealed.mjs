#!/usr/bin/env node
// bp's tests run bp, and bp can end processes: its stop scripts, which the fake ssh would run on this machine, and its kill by port.
// A wrong number in a test once sent SIGKILL to every process the developer owned. No test ends a process any more (see the first
// lines of each test file), and the tests still run only where the operating system itself keeps their signals in: inside a macOS
// sandbox that lets a process signal the processes of its own sandbox and nothing else. A mistake in a test or in bp can then end the
// test run's own processes at most.
//
//   npm test                       runs every test, sealed (this file is what `npm test` starts)
//   npm test -- test/bp.test.mjs   one file, sealed
//
// Each test file calls requireSeal() first, so `node --test` on its own refuses to run them.
import { spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

// Everything is allowed but a signal to a process outside the sandbox. /bin/ps is set-uid, which a sandbox refuses to start unless it
// runs outside of it; ps sends no signals.
const PROFILE = '(version 1)(allow default)(deny signal)(allow signal (target same-sandbox))(allow process-exec (literal "/bin/ps") (with no-sandbox))';
const HOW = 'run them with `npm test` in bp/ (one file: `npm test -- test/<file>`), which starts them inside a sandbox no signal can leave';

// True when this process cannot signal the process that started the run, which is outside the seal and belongs to the same user.
// The proof is the attempt itself (signal 0 delivers nothing), not a variable somebody set: a run that is not sealed can reach it.
export const sealed = () => {
  const pid = Number(process.env.BP_TEST_OUTSIDE);
  if (!Number.isInteger(pid) || pid <= 1) return false;
  const [uid, ...cmd] = spawnSync('/bin/ps', ['-o', 'uid=,command=', '-p', String(pid)], { encoding: 'utf8' }).stdout.trim().split(/\s+/);
  if (Number(uid) !== process.getuid() || !cmd.join(' ').includes('sealed.mjs')) return false;
  try { process.kill(pid, 0); return false; } catch (e) { return e.code === 'EPERM'; }
};

export const requireSeal = () => {
  if (sealed()) return;
  console.error(`bp's tests do not run unsealed, because they run bp, which can end processes: ${HOW}`);
  process.exit(1);
};

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  const fail = (m) => { console.error(m); process.exit(1); };
  if (process.platform !== 'darwin') fail(`bp's tests run only inside a sandbox that keeps their signals in, and this runner knows the macOS one (sandbox-exec) only`);
  if (spawnSync('sandbox-exec', ['-p', PROFILE, '/usr/bin/true']).status !== 0) {
    fail(`bp's tests could not start their sandbox (sandbox-exec). Inside another tool's sandbox a second one cannot be opened: run npm test from a plain terminal`);
  }
  const r = spawnSync('sandbox-exec', ['-p', PROFILE, process.execPath, '--test', ...process.argv.slice(2)], { stdio: 'inherit', env: { ...process.env, BP_TEST_OUTSIDE: String(process.pid) } });
  process.exit(r.status ?? 1);
}
