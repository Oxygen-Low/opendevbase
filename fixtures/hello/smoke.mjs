import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const child = spawn(process.execPath, [fileURLToPath(new URL('./server.mjs', import.meta.url))], {
  stdio: ['ignore', 'pipe', 'inherit'], env: { ...process.env, PORT: '0' },
});
const ended = once(child, 'exit');
const timer = setTimeout(() => child.kill('SIGKILL'), 8000);
try {
  const lines = createInterface({ input: child.stdout });
  const [port] = await Promise.race([once(lines, 'line'), ended.then(() => { throw Error('fixture did not start'); })]);
  assert.match(port, /^\d+$/);
  const res = await fetch(`http://127.0.0.1:${port}/`, { redirect: 'error', signal: AbortSignal.timeout(3000) });
  assert.equal(res.status, 200);
  assert.equal(await res.text(), 'OpenDevBase site online\n');
  console.log('fixture HTTP OK');
} finally {
  child.kill();
  try { await ended; } finally { clearTimeout(timer); }
}
