import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { makeDevelopmentPanel } from './panel.js';

const origins = new Set();
const app = makeDevelopmentPanel(origins);
app.get('/', async () => ({ name: 'OpenDevBase', service: 'backend', status: 'running' }));
app.get('/api/time', async () => ({ time: new Date().toISOString() }));

let tunnel;
let closing = false;
async function shutdown(code) {
  if (closing) return;
  closing = true;
  process.exitCode = code;
  tunnel?.kill();
  await app.close();
}
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => shutdown(0));

const address = await app.listen({ host: '127.0.0.1', port: 3000 });
console.log(`Backend and panel API: ${address}`);
if (!existsSync('/opt/opendevbase/ops/broker.py')) {
  console.warn('Ubuntu broker not installed: sign-in and hosting require the setup in docs/ubuntu.md.');
}

if (process.argv.includes('--tunnel')) {
  tunnel = spawn('cloudflared', ['tunnel', '--url', 'http://127.0.0.1:4200']);
  // Trust the Quick Tunnel URL announced by our child, never an incoming Host header.
  for (const input of [tunnel.stdout, tunnel.stderr]) {
    createInterface({ input }).on('line', line => {
      const match = line.match(/\|\s*(https:\/\/[a-z0-9-]+\.trycloudflare\.com)\/?\s*\|/);
      if (match) origins.add(match[1]);
      console.log(line);
    });
  }
  tunnel.once('error', error => {
    console.error('Cannot start cloudflared:', error.message);
    shutdown(1);
  });
  tunnel.once('exit', code => shutdown(code ?? 1));
}
