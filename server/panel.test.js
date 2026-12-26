import test from 'node:test';
import assert from 'node:assert/strict';
import { makeDevelopmentPanel, makePanel } from './panel.js';

test('development permits only loopback and the registered tunnel, production stays HTTPS-only', async t => {
  const origins = new Set();
  const app = makeDevelopmentPanel(origins, () => assert.fail('unexpected broker call'));
  t.after(() => app.close());
  const status = async origin => (await app.inject({ method: 'POST', url: '/api/panel',
    headers: { origin, 'x-odb-panel': '1' }, payload: { op: 'status' } })).statusCode;
  const tunnel = 'https://sample.trycloudflare.com';
  assert.equal(await status('http://localhost:4200'), 401);
  assert.equal(await status('http://127.0.0.1:4200'), 401);
  assert.equal(await status(tunnel), 403);
  origins.add(tunnel);
  assert.equal(await status(tunnel), 401);
  assert.equal(await status('https://other.trycloudflare.com'), 403);
  assert.throws(() => makePanel('http://localhost:4200'), /HTTPS/);
});

const origin = 'https://panel.example.test';
const headers = { origin, 'x-odb-panel': '1' };
const token = 'a'.repeat(43);
const cookie = `__Host-odb=${token}`;

function setup(t, broker) {
  const app = makePanel(origin, broker);
  t.after(() => app.close());
  return (payload, h = headers) => app.inject({ method: 'POST', url: '/api/panel', headers: h, payload });
}

test('only exact-origin marked POST requests can reach the broker; no CORS reflection', async (t) => {
  const calls = [];
  const post = setup(t, (request) => calls.push(request));
  for (const h of [{ origin }, { 'x-odb-panel': '1' }, { ...headers, origin: 'https://other.test' }]) {
    const reply = await post({ op: 'login', args: { ticket: 'sample' } }, h);
    assert.equal(reply.statusCode, 403);
    assert.equal(reply.headers['access-control-allow-origin'], undefined);
    assert.equal(reply.headers['cache-control'], 'no-store');
  }
  assert.deepEqual(calls, []);
});

test('ticket exchange returns only success and sets a secure host-only cookie', async (t) => {
  const calls = [];
  const post = setup(t, (r) => { calls.push(r); return { session: token }; });
  const reply = await post({ op: 'login', args: { ticket: 'sample' } });
  assert.deepEqual(calls, [{ op: 'login', args: { ticket: 'sample' }, token: '' }]);
  assert.equal(reply.statusCode, 200);
  assert.deepEqual(reply.json(), { ok: true });
  assert.equal(reply.headers['set-cookie'].split(';')[0], cookie);
  for (const flag of ['Path=/', 'HttpOnly', 'Secure', 'SameSite=Strict', 'Max-Age=28800']) {
    assert.ok(reply.headers['set-cookie'].split('; ').includes(flag));
  }
  assert.doesNotMatch(reply.headers['set-cookie'], /Domain=/i);
});

test('protected operations accept identity only from one valid session cookie', async (t) => {
  const calls = [];
  const post = setup(t, r => { calls.push(r); return { ok: true }; });
  for (const h of [headers, { ...headers, cookie: `other=${token}` },
    { ...headers, cookie: '__Host-odb=short' }, { ...headers, cookie: `${cookie}; ${cookie}` }]) {
    assert.equal((await post({ op: 'status' }, h)).statusCode, 401);
  }
  const h = { ...headers, cookie: `theme=light; ${cookie}` };
  for (const payload of [{ op: 'shell' }, { op: 'status', token }, { op: 'role', args: [] },
    { op: 'role', args: { name: 'odb-sam' } }, { op: 'status', args: { actor: 'root' } }]) {
    assert.equal((await post(payload, h)).statusCode, 400);
  }
  assert.deepEqual(calls, []);
  for (const role of ['admin', 'user']) {
    const args = { name: 'odb-sam', role };
    assert.equal((await post({ op: 'role', args }, h)).statusCode, 200);
    assert.deepEqual(calls.at(-1), { op: 'role', args, token });
  }
});

test('passes the broker’s account and site selectors unchanged; deploy returns its published release', async (t) => {
  const calls = [];
  const release = { release: 'release-from-broker', url: 'https://site.test' };
  const post = setup(t, r => { calls.push(r); return r.op === 'deploy' ? release : { ok: true }; });
  for (const [op, args] of [
    ['create', { name: 'odb-river', key: 'public-key-input' }], ['add', { domain: 'site.test' }],
    ['activate', { id: 'selected-site' }], ['deploy', { id: 'selected-site', repo: 'https://github.com/org/repo' }],
  ]) {
    const r = await post({ op, args }, { ...headers, cookie });
    assert.equal(r.statusCode, 200);
    assert.deepEqual(calls.at(-1), { op, args, token });
    assert.deepEqual(r.json(), op === 'deploy' ? release : { ok: true });
  }
});

test('revoked session and successful logout expire the cookie; permission denials do not', async (t) => {
  const post = setup(t, ({ op }) => op === 'logout' ? { ok: true } :
    { code: 403, error: op === 'status' ? 'sign in again' : 'admin required' });
  const h = { ...headers, cookie };
  const denied = await post({ op: 'role', args: { name: 'odb-sam', role: 'admin' } }, h);
  assert.equal(denied.statusCode, 403);
  assert.deepEqual(denied.json(), { error: 'admin required' });
  assert.equal(denied.headers['set-cookie'], undefined);
  for (const op of ['status', 'logout']) {
    const reply = await post({ op }, h);
    assert.equal(reply.statusCode, op === 'status' ? 403 : 200);
    assert.match(reply.headers['set-cookie'], /^__Host-odb=;/);
    assert.match(reply.headers['set-cookie'], /Max-Age=0/);
  }
});

test('rejects excessive, malformed or unavailable requests without disclosing input or broker diagnostics', async (t) => {
  const post = setup(t, () => { throw new Error('private detail'); });
  const h = { ...headers, 'content-type': 'application/json' };
  for (const [body, code] of [[{ op: 'login', args: { ticket: 'a'.repeat(8500) } }, 413],
    ['private detail', 400], [{ op: 'login', args: { ticket: 'sample' } }, 503]]) {
    const reply = await post(body, h);
    assert.equal(reply.statusCode, code);
    assert.equal(reply.headers['cache-control'], 'no-store');
    assert.doesNotMatch(reply.body, /private detail/);
  }
});

test('unexpected broker responses cannot reach JavaScript as session data or false success', async (t) => {
  const post = setup(t, ({ op }) => op === 'login' ? { session: 'invalid' } : { session: token });
  for (const payload of [{ op: 'login', args: { ticket: 'sample' } }, { op: 'status' }, { op: 'logout' }]) {
    const r = await post(payload, { ...headers, cookie });
    assert.equal(r.statusCode, 503);
    assert.equal(r.headers['set-cookie'], undefined);
    assert.doesNotMatch(r.body, new RegExp(token));
  }
});

test('concurrency cap rejects new work and releases capacity when the broker finishes', { timeout: 4000 }, async (t) => {
  let started, release;
  const full = new Promise(r => { started = r; });
  const gate = new Promise(r => { release = r; });
  let count = 0;
  const post = setup(t, async () => { if (++count === 16) started(); await gate; return { ok: true }; });
  const request = () => post({ op: 'logout' }, { ...headers, cookie });
  const running = Promise.all(Array.from({ length: 16 }, request));
  try {
    await Promise.race([full, running.then(() => assert.fail('broker never reached capacity'))]);
    assert.equal((await request()).statusCode, 429);
  } finally { release(); }
  await running;
  assert.equal((await request()).statusCode, 200);
});

test('serves health over a real loopback connection, without consulting the broker', async (t) => {
  const app = makePanel(origin, () => assert.fail('broker called'));
  t.after(() => app.close());
  const base = await app.listen({ host: '127.0.0.1', port: 0 });
  const reply = await fetch(`${base}/api/health`);
  assert.equal(reply.status, 200);
  const health = await reply.json();
  assert.equal(health.status, 'ok');
  assert.ok(Number.isFinite(Date.parse(health.time)));
  assert.equal((await fetch(`${base}/api/panel`)).status, 404);
});

test('mailbox list strips secrets and create accepts only site id, local part and password', async t => {
  const calls=[];
  const post=setup(t,r=>{ calls.push(r.op); return r.op==='mail-create'?{ok:true}:{enabled:true,url:'https://webmail.edge.test/',boxes:[{address:'hi@shop.test',state:'ready',password:'must-not-return'}]}; });
  const h={...headers,cookie};
  const list=await post({op:'mail-list',args:{id:'s'}},h);
  assert.equal(list.statusCode,200); assert.deepEqual(list.json().boxes,[{address:'hi@shop.test',state:'ready'}]);
  const payload={op:'mail-create',args:{id:'s',local:'hi',password:'only-a-test-phrase'}};
  assert.equal((await post(payload,h)).statusCode,200);
  assert.equal((await post({...payload,args:{...payload.args,owner:'root'}},h)).statusCode,400);
  assert.equal((await post(payload)).statusCode,401);
  assert.deepEqual(calls,['mail-list','mail-create']);
});

test('dns record operations are allowlisted, stripped and owner-scoped', async t => {
  const calls=[];
  const post=setup(t,r=>{ calls.push(r.op);
    if (r.op==='dns-add'||r.op==='dns-remove') return {ok:true};
    return {records:[{id:'1',name:'@',type:'A',content:'192.0.2.7',ttl:300,secret:'must-not-return'}]}; });
  const h={...headers,cookie};
  const list=await post({op:'dns-list',args:{id:'s'}},h);
  assert.equal(list.statusCode,200);
  assert.deepEqual(list.json(),{records:[{id:'1',name:'@',type:'A',content:'192.0.2.7',ttl:300}]});
  const payload={op:'dns-add',args:{id:'s',name:'www',type:'A',content:'192.0.2.7'}};
  assert.equal((await post(payload,h)).statusCode,200);
  assert.equal((await post({...payload,args:{...payload.args,zone:'other.test'}},h)).statusCode,400);
  assert.equal((await post({op:'dns-remove',args:{id:'s',record:'1'}},h)).statusCode,200);
  assert.equal((await post(payload)).statusCode,401);
  assert.deepEqual(calls,['dns-list','dns-add','dns-remove']);
});

test('certificate status operations are allowlisted, stripped and owner-scoped', async t => {
  const calls=[];
  const post=setup(t,r=>{ calls.push(r.op);
    if (r.op==='tls-secure') return {state:'pending',issuer:null,expires:null,days:null,key:'must-not-return'};
    return {state:'secured',issuer:"Let's Encrypt",expires:4070908800,days:88,secret:'must-not-return'}; });
  const h={...headers,cookie};
  const status=await post({op:'tls-status',args:{id:'s'}},h);
  assert.equal(status.statusCode,200);
  assert.deepEqual(status.json(),{state:'secured',issuer:"Let's Encrypt",expires:4070908800,days:88});
  const payload={op:'tls-secure',args:{id:'s'}};
  const secured=await post(payload,h);
  assert.equal(secured.statusCode,200);
  assert.deepEqual(secured.json(),{state:'pending',issuer:null,expires:null,days:null});
  assert.equal((await post({...payload,args:{...payload.args,force:'1'}},h)).statusCode,400);
  assert.equal((await post(payload)).statusCode,401);
  assert.deepEqual(calls,['tls-status','tls-secure']);
});

test('a malformed certificate status is never passed to JavaScript as success', async t => {
  const post=setup(t,()=>({state:'unknown',issuer:null,expires:null,days:null}));
  const reply=await post({op:'tls-status',args:{id:'s'}},{...headers,cookie});
  assert.equal(reply.statusCode,503);
  assert.doesNotMatch(reply.body,/unknown/);
});
