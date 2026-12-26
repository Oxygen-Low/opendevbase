import Fastify from 'fastify';
import { execFile } from 'node:child_process';

const sessionFormat = /^[A-Za-z0-9_-]{43}$/;
const cookieFlags = '; Path=/; Secure; HttpOnly; SameSite=Strict';
const expiredCookie = `__Host-odb=${cookieFlags}; Max-Age=0`;
const fields = {
  'mail-list': ['id'], 'mail-create': ['id','local','password'],
  'dns-list': ['id'], 'dns-add': ['id','name','type','content'], 'dns-remove': ['id','record'],
  'tls-status': ['id'], 'tls-secure': ['id'],
  login: ['ticket'], logout: [], status: [], create: ['name', 'key'],
  role: ['name', 'role'], add: ['domain'], activate: ['id'], deploy: ['id', 'repo'],
};

function validRequest(body) {
  if (!body || typeof body.op !== 'string' || !Object.hasOwn(fields, body.op) ||
      !Object.keys(body).every(k => k === 'op' || k === 'args')) return false;
  const { args = {} } = body;
  const expected = fields[body.op];
  return args !== null && typeof args === 'object' && !Array.isArray(args) &&
    Object.keys(args).length === expected.length &&
    expected.every(k => Object.hasOwn(args, k) && typeof args[k] === 'string');
}

function readSession(header = '') {
  const prefix = '__Host-odb=';
  const cookies = header.split(';').map(value => value.trim()).filter(value => value.startsWith(prefix));
  const token = cookies.length === 1 ? cookies[0].slice(prefix.length) : '';
  return sessionFormat.test(token) ? token : '';
}

function callBroker(request) {
  return new Promise((resolve, reject) => {
    // The only privileged command; request data is never an argument or shell input.
    const child = execFile('/usr/bin/sudo', ['-n', '--', '/opt/opendevbase/ops/broker.py', 'api'],
      { timeout: 260_000, maxBuffer: 131_072 }, (error, stdout) => {
        if (error) return reject(new Error('broker unavailable'));
        try { resolve(JSON.parse(stdout)); }
        catch { reject(new Error('invalid broker response')); }
      });
    child.stdin.on('error', reject);
    child.stdin.end(JSON.stringify(request));
  });
}

export function makePanel(origin, broker = callBroker) {
  if (new URL(origin).protocol !== 'https:' || new URL(origin).origin !== origin) {
    throw new Error('Configure ODB_ORIGIN as an exact HTTPS origin');
  }
  return panelApi(new Set([origin]), broker);
}

export function makeDevelopmentPanel(origins, broker = callBroker) {
  origins.add('http://localhost:4200');
  origins.add('http://127.0.0.1:4200');
  return panelApi(origins, broker);
}

function panelApi(origins, broker) {
  const app = Fastify({ logger: false, bodyLimit: 8192 });
  let inflight = 0;
  app.get('/api/health', async () => ({ status: 'ok', time: new Date().toISOString() }));
  // Do not echo parser diagnostics, request bodies, child-process errors, or stack traces.
  app.setErrorHandler((error, _req, reply) => {
    const code = [400, 413, 415].includes(error.statusCode) ? error.statusCode : 503;
    return reply.code(code).send({ error: code === 503 ? 'broker unavailable' : 'invalid request body' });
  });
  app.post('/api/panel', {
    onRequest: async (req, reply) => {
      reply.header('Cache-Control', 'no-store');
      if (!origins.has(req.headers.origin) || req.headers['x-odb-panel'] !== '1') {
        return reply.code(403).send({ error: 'origin rejected' });
      }
    },
  }, async (req, reply) => {
    if (!validRequest(req.body)) return reply.code(400).send({ error: 'invalid operation' });
    const { op, args = {} } = req.body;
    const token = op === 'login' ? '' : readSession(req.headers.cookie);
    if (op !== 'login' && !token) return reply.code(401).send({ error: 'sign in first' });
    if (inflight >= 16) return reply.code(429).send({ error: 'busy; retry' });
    inflight++;
    try {
      const result = await broker({ op, args, token });
      if (!result || typeof result !== 'object' || Array.isArray(result)) throw new Error('invalid result');
      if (typeof result.error === 'string') {
        const code = [400, 403, 409, 503].includes(result.code) ? result.code : 503;
        if (code === 403 && result.error === 'sign in again') reply.header('Set-Cookie', expiredCookie);
        return reply.code(code).send({ error: result.error });
      }
      if (op === 'login') {
        if (typeof result.session !== 'string' || !sessionFormat.test(result.session)) throw new Error('invalid session');
        reply.header('Set-Cookie', `__Host-odb=${result.session}${cookieFlags}; Max-Age=28800`);
        return { ok: true };
      }
      if (op === 'dns-list') {
        const {records}=result;
        if (!Array.isArray(records) || records.length>100) throw new Error('invalid dns records');
        return {records:records.map(({id,name,type,content,ttl})=>{
          if (typeof id!=='string' || typeof name!=='string' || typeof type!=='string' ||
              typeof content!=='string' || !Number.isInteger(ttl)) throw new Error('invalid dns record');
          return {id,name,type,content,ttl};
        })};
      }
      if (op === 'tls-status' || op === 'tls-secure') {
        const {state,issuer,expires,days}=result;
        if (!['secured','pending','expired'].includes(state) ||
            (issuer!==null && typeof issuer!=='string') ||
            (expires!==null && !Number.isInteger(expires)) ||
            (days!==null && !Number.isInteger(days))) throw new Error('invalid certificate status');
        return {state,issuer,expires,days};
      }
      if (op === 'status') {
        const { actor, role, users, sites } = result;
        if (typeof actor !== 'string' || !['admin', 'user'].includes(role) ||
            !Array.isArray(users) || !Array.isArray(sites)) throw new Error('invalid status');
        return { actor, role, users, sites };
      }
      if (op === 'mail-list') {
        const {enabled,url,boxes}=result;
        if (typeof enabled!=='boolean' || !Array.isArray(boxes) || boxes.length>25 ||
            (enabled ? typeof url!=='string' || !/^https:\/\/webmail\.[a-z0-9.-]+\/$/.test(url) : url!==null)) throw new Error('invalid mail inventory');
        return {enabled,url,boxes:boxes.map(({address,state})=>{
          if (typeof address!=='string' || !['ready','pending'].includes(state)) throw new Error('invalid mailbox');
          return {address,state};
        })};
      }
      if (op === 'deploy') {
        if (typeof result.release !== 'string' || typeof result.url !== 'string') throw new Error('invalid release');
        return { release: result.release, url: result.url };
      }
      if (result.ok !== true) throw new Error('missing acknowledgement');
      if (op === 'logout') reply.header('Set-Cookie', expiredCookie);
      return { ok: true };
    } finally { inflight--; }
  });
  return app;
}
