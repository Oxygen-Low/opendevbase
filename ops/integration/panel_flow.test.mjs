import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { makePanel } from '../../server/panel.js';

const fixture = fileURLToPath(new URL('./panel_fixture.py', import.meta.url));

test('root promotes an existing tenant across HTTP and SQLite; revoked sessions cannot be reused', async (t) => {
  const directory = await mkdtemp(join(tmpdir(), 'odb-panel-test-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  function call(action, input) {
    const p = spawnSync('python3', [fixture, join(directory, 'db'), action], {
      encoding: 'utf8', input: input === undefined ? undefined : JSON.stringify(input),
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' }, timeout: 15000,
    });
    assert.equal(p.status, 0, p.stderr);
    return JSON.parse(p.stdout);
  }
  const origin = 'https://panel.example.test';
  const app = makePanel(origin, async (req) => call('rpc', req));
  const address = await app.listen({ host: '127.0.0.1', port: 0 });
  t.after(() => app.close());
  const post = (op, args = {}, cookie = '') => fetch(address + '/api/panel', {
    method: 'POST', headers: { Origin: origin, Cookie: cookie, 'Content-Type': 'application/json', 'X-ODB-Panel': '1' },
    body: JSON.stringify({ op, args }),
  });
  async function login(ticket) {
    const res = await post('login', { ticket });
    assert.equal(res.status, 200);
    return res.headers.get('set-cookie').split(';', 1)[0];
  }
  const [rt, ut] = call('init');
  const root = await login(rt), user = await login(ut);
  const update = { name: 'odb-alice', role: 'admin' };
  assert.equal((await post('role', update, user)).status, 403);
  assert.equal((await post('add', { domain: 'one.test' }, user)).status, 200);
  const before = await (await post('status', {}, user)).json();
  assert.equal(before.sites[0].ns.length, 2);
  assert.equal(before.role, 'user');
  assert.equal((await post('role', update, root)).status, 200);
  const stale = await post('status', {}, user);
  assert.ok([401, 403].includes(stale.status));
  assert.equal((await post('login', { ticket: ut })).status, 403);
  const fresh = await login(call('new-ticket'));
  const after = await (await post('status', {}, fresh)).json();
  assert.equal(after.role, 'admin');
  assert.ok(after.users.some((u) => u.name === 'odb-alice' && u.role === 'admin'));
  assert.deepEqual(after.sites, before.sites);
});
