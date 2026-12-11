# OpenDevBase v1: delegate a domain, publish a Git-backed Node website

## Goal

An Ubuntu administrator can create users and assign roles, and each user can delegate a domain to OpenDevBase and serve a Git checkout over HTTPS without gaining access to another user’s files or the host shell.

## Current context and assumptions

- Plan only. Inspected `main` at `cc2a070`. Only `.gitattributes` is tracked. The existing root npm/Angular project, `server/`, README, editor configuration and TypeScript configuration are untracked user work. Do not reset, regenerate, stage the entire tree, or accidentally commit `server/node_modules/`. If HEAD or these inputs change, re-read them before applying any edit. The commit commands below are for the later, authorized implementation run only; skip commits if that authorization is withheld.
- `src/app/app.ts` constructs `ApiService` and calls `refresh()`; `src/app/api.service.ts` GETs `/api/health`, `proxy.conf.json` forwards it to the Fastify listener, and `src/app/app.spec.ts` flushes that request with Angular’s HTTP test controller. `server/server.js` has `/`, `/api/health` and `/api/time`; **no** users, database, sites or deployment code. Its reflective CORS is for the dev scaffold only. Never put privileged routes on that listener.
- Planning machine: Windows, Node v22.17.0, npm 11.17.0. Bash and Git are present; `systemctl`, Caddy and `named` were not on PATH. No install, build, test, service start, DNS change or VM provisioning was run in plan mode. Expected outputs below are acceptance criteria, not observed results.
- Target: dedicated Ubuntu 24.04 LTS hosting VM with systemd and cgroups v2, plus **two independently reachable authoritative PowerDNS endpoints** (one may run on the hosting VM). Provider controls a separate DNS suffix for the panel and nameserver hostnames. No Cloudflare account is required. V1 is one hosting origin, public HTTPS GitHub repositories, IPv4 apex domains, and one Node process per site. No reselling, email, arbitrary DNS editor, CDN, DDoS mitigation or production HA claim.
- Login means proof of an existing Linux identity, **not** sending the Ubuntu root password to Node. `sudo odb-login` at the Ubuntu console authenticates UID 0; key-based SSH does the same for managed users. A short-lived single-use ticket signs the browser into that identity. Root SSH/password login need not be enabled. Managed usernames begin with `odb-`; roles are `user` and `admin`. Root is always admin and cannot be demoted. Creating a user requires their **public** Ed25519 key; no private key or password enters the panel.
- Admin host access is real, not an “admin” label: the signed-in admin sees how to open the Ubuntu terminal and SFTP client using their own SSH identity. Both channels reauthorize at connection time and can operate outside `/srv/opendevbase/users`. V1 deliberately uses native SSH/SFTP for this step-up, not a general-purpose HTTP shell. The root operator can use the existing Ubuntu console directly. If an embedded browser terminal is later required, treat that as a separate security-reviewed feature.

## Architecture / proposed approach

Ship the existing Angular build behind Caddy and a separate loopback-only Fastify panel API; Fastify passes a small JSON vocabulary to a root-owned local broker, which alone maps OS identities to roles, sessions and domain ownership in SQLite. The broker proves registrar delegation before provisioning the zone on both authoritative servers, clones/builds as the site owner in a restricted Linux filesystem, and starts a systemd-isolated Node service behind Caddy. Use OpenSSH for privileged interactive work rather than passing shell text, paths, usernames or Git URLs into a root shell.

**Operator journey:** Create account → user obtains login ticket → add `example.com` → copy the two **claim-specific** NS hostnames to the registrar → check delegation → deploy a public Git URL → open `https://example.com`. A deploy reports success only after a real upstream probe and successful proxy reload. Keep the previous release on failed redeploy. A pending reservation is not ownership.

**File map:** `src/app/panel.*` owns the browser workflow; `server/panel.js` and `server/panel-main.js` own transport only; `ops/core.py` owns SQLite rules, `ops/accounts.py` Linux identities, `ops/dnsops.py` authoritative DNS, `ops/deploy.py` build/promotion and `ops/broker.py` dispatch. `ops/odb-*`, `ops/Caddyfile`, sudoers and SSH snippets are deployment assets. The only existing application files changed are `src/app/app.ts`, `src/app/app.html` and `src/app/app.spec.ts`.

## Execution conventions

All paths below are from repo root unless they begin `/`. Runtime paths are on a **disposable Ubuntu VM** until final acceptance. Never try privileged steps on the Windows planning host. `ops/` Python files below are installed into `/opt/opendevbase/ops` root-owned, not writable by the panel or tenants. Bash is the command language. Standard-library Python tests use `python3 -m unittest`; install `python3-dnspython` for real delegation queries. One code block per named file unless marked **append** or **replace**. If a task changes existing untracked scaffold code, establish a user-approved scaffold baseline first; do not silently commit it with feature changes.

### 0. Baseline and lab contract (two 3-minute checks, no product edit)

1. `git status --short --branch; git ls-files; git log -1 --oneline`. Expected initial tracked set: `.gitattributes`. Run `npm test -- --watch=false` and `npm run build` separately; expect the two existing App tests and an Angular bundle, or record actual failures before proceeding. Check `git diff --cached --quiet` before the first scoped commit. With owner approval, baseline **only** the confirmed scaffold files with explicit paths; otherwise leave it untracked and do not commit any changed scaffold path without approval. Never use `git add .`.
2. On throwaway hosts provision DNS/API, a real test domain, disposable Ed25519 keys and an independent browser workstation. Fill the configuration values in task 16c from operator inventory, not guesses. Reserve one DNS suffix such as `edge.operator.example` on a DNS service **outside** the zones this product will create. Publish wildcard A records `*.a.edge.operator.example` → NS1 and `*.b.edge.operator.example` → NS2, and `panel.edge.operator.example` → hosting IP. Use dedicated distinct public NS addresses; allow UDP **and TCP** 53 on both, HTTPS/HTTP 443/80 on origin, and SSH from management addresses. Keep DNS APIs private. The `.example` names and TEST-NET addresses in this plan are documentation only.

## Feature tasks

Each numbered slice is about 2–5 focused minutes of editing with the supplied blocks; downloads, builds, delegation, operator setup and lab soak time are separate elapsed-time gates. For tests of OS behavior, RED/GREEN run on the disposable VM, never against a customer domain. Do not skip RED because a block looks correct. If a baseline failure or unavailable lab prevents a check, record the blocker; do not mark that gate green.

### 1. Give root its Ubuntu identity and create private state

**RED.** **Create** `ops/test_identity.py`:

```python
import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        self.assertEqual(core.role(db, 'root'), 'admin')
        with self.assertRaises(PermissionError): core.role(db, 'nobody')
```

Run `python3 -m unittest ops.test_identity -v`; expect missing `ops.core`.

**GREEN.** **Create** `ops/core.py`:

```python
import hashlib
import re
import secrets
import sqlite3
import time
import uuid


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('user','admin')));
        CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sites(id TEXT PRIMARY KEY, name TEXT NOT NULL, owner TEXT NOT NULL, live INTEGER NOT NULL DEFAULT 0, release TEXT, UNIQUE(name,owner));
        CREATE UNIQUE INDEX IF NOT EXISTS one_live ON sites(name) WHERE live=1;
    """)
    return db


def role(db, name):
    if name == 'root': return 'admin'
    row = db.execute('SELECT role FROM users WHERE name=?', (name,)).fetchone()
    if not row: raise PermissionError('unknown account')
    return row[0]
```


**Verify.** `python3 -m unittest ops.test_identity -v` → `Ran 1 test`, `OK`. Also run `python3 -m unittest discover -s ops -p "test_*.py"` after every core slice; expect `OK`.

**Commit after green:**

```bash
git add -- ops/core.py ops/test_identity.py && git commit -m "feat(identity): map Ubuntu root to immutable admin"
```

### 2. Consume login tickets once and expire browser sessions

**RED.** **Create** `ops/test_tickets.py`:

```python
import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        t = core.issue(db, 'root', 'ticket', 10)
        s = core.redeem(db, t, 11)
        self.assertEqual(core.principal(db, s, 12), 'root')
        for f in [lambda: core.redeem(db,t,12), lambda: core.principal(db,s,30000), lambda: core.principal(db,t,12)]:
            with self.assertRaises(PermissionError): f()
        self.assertNotIn(s, str([tuple(r) for r in db.execute('select * from tokens')]))
```

Run `python3 -m unittest ops.test_tickets -v`; expect `core.issue` absent.

**GREEN.** **Append to** `ops/core.py`:

```python
def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue(db, name, kind, now):
    role(db, name)
    value = secrets.token_urlsafe(32)
    with db:
        db.execute('DELETE FROM tokens WHERE expires<=?', (now,))
        db.execute('INSERT INTO tokens VALUES(?,?,?,?)', (digest(value), name, kind, now + {'ticket':60,'session':28800}[kind]))
    return value


def redeem(db, token, now):
    with db:
        row = db.execute("DELETE FROM tokens WHERE hash=? AND kind='ticket' AND expires>? RETURNING name", (digest(token),now)).fetchone()
        if not row: raise PermissionError('invalid ticket')
    return issue(db, row[0], 'session', now)


def principal(db, token, now):
    row = db.execute("SELECT name FROM tokens WHERE hash=? AND kind='session' AND expires>?", (digest(token),now)).fetchone()
    if not row: raise PermissionError('sign in again')
    role(db, row[0])
    return row[0]
```


**Verify.** `python3 -m unittest ops.test_tickets -v` → `Ran 1 test`, `OK`. Also run `python3 -m unittest discover -s ops -p "test_*.py"` after every core slice; expect `OK`.

**Commit after green:**

```bash
git add -- ops/core.py ops/test_tickets.py && git commit -m "feat(auth): exchange one-time tickets for expiring sessions"
```

### 3. Gate role changes and revoke existing sessions

**RED.** **Create** `ops/test_roles.py`:

```python
import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        db.execute("insert into users values('odb-alice','user')")
        s = core.issue(db,'odb-alice','session',1)
        with self.assertRaises(PermissionError): core.change(db,'odb-alice','odb-alice','admin')
        with self.assertRaises(ValueError): core.change(db,'root','root','user')
        core.change(db,'root','odb-alice','admin')
        self.assertEqual(core.role(db,'odb-alice'),'admin')
        with self.assertRaises(PermissionError): core.principal(db,s,2)
```

Run `python3 -m unittest ops.test_roles -v`; expect `core.change` absent.

**GREEN.** **Append to** `ops/core.py`:

```python
def admin(db, actor):
    if role(db, actor) != 'admin': raise PermissionError('admin required')


def username(value):
    if not re.fullmatch(r'odb-[a-z][a-z0-9]{0,19}', value): raise ValueError('invalid managed username')
    return value


def change(db, actor, name, value):
    admin(db, actor)
    username(name)
    if value not in ('admin','user'): raise ValueError('invalid role')
    with db:
        if db.execute('UPDATE users SET role=? WHERE name=?', (value,name)).rowcount != 1: raise ValueError('unknown managed account')
        db.execute('DELETE FROM tokens WHERE name=?', (name,))
```


**Verify.** `python3 -m unittest ops.test_roles -v` → `Ran 1 test`, `OK`. Also run `python3 -m unittest discover -s ops -p "test_*.py"` after every core slice; expect `OK`.

**Commit after green:**

```bash
git add -- ops/core.py ops/test_roles.py && git commit -m "feat(auth): authorize role changes and invalidate tickets"
```

### 4. Return registrar instructions without letting a pending claim squat a name

**RED.** **Create** `ops/test_domains.py`:

```python
import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        a = core.reserve(db, 'odb-a', 'Example.COM', ['com'], 'edge.operator.com')
        b = core.reserve(db, 'odb-b', 'example.com', ['com'], 'edge.operator.com')
        self.assertNotEqual(a['id'], b['id'])
        self.assertEqual(core.reserve(db,'odb-a','example.com',['com'],'edge.operator.com')['id'],a['id'])
        self.assertEqual(len(core.servers(a,'edge.operator.com')),2)
        with self.assertRaises(ValueError): core.reserve(db,'odb-a','../../etc',['com'],'edge.operator.com')
        with self.assertRaises(ValueError): core.reserve(db,'odb-a','operator.com',['com'],'edge.operator.com')
```

Run `python3 -m unittest ops.test_domains -v`; expect `core.reserve` absent.

**GREEN.** **Append to** `ops/core.py`:

```python
def reserve(db, owner, raw, parents, suffix):
    name = raw.lower()
    label, sep, parent = name.partition('.')
    if not sep or parent not in parents or not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',label) or len(name)>253 or suffix==name or suffix.endswith('.'+name):
        raise ValueError('choose a supported registrable domain')
    with db:
        db.execute('BEGIN IMMEDIATE')
        prior=db.execute('SELECT * FROM sites WHERE name=? AND owner=?',(name,owner)).fetchone()
        if prior: return dict(prior)
        if db.execute('SELECT count(*) FROM sites WHERE owner=?',(owner,)).fetchone()[0]>=20: raise ValueError('20-site limit')
        sid=uuid.uuid4().hex
        db.execute('INSERT INTO sites(id,name,owner) VALUES(?,?,?)',(sid,name,owner))
    return dict(db.execute('SELECT * FROM sites WHERE id=?',(sid,)).fetchone())


def servers(site,suffix):
    return [site['id']+'.'+side+'.'+suffix for side in ('a','b')]


def owned(db,actor,sid):
    row=db.execute('SELECT * FROM sites WHERE id=? AND owner=?',(sid,actor)).fetchone()
    if not row: raise PermissionError('not your site')
    return dict(row)
```


**Verify.** `python3 -m unittest ops.test_domains -v` → `Ran 1 test`, `OK`. Also run `python3 -m unittest discover -s ops -p "test_*.py"` after every core slice; expect `OK`.

**Commit after green:**

```bash
git add -- ops/core.py ops/test_domains.py && git commit -m "feat(domains): issue unique nameserver pairs per claimant"
```

### 5. Require the exact public parent referral and restrict Git input

**RED.** **Create** `ops/test_inputs.py`:

```python
import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        self.assertTrue(core.matches(['B.example.','a.example.'],['a.example','b.example']))
        self.assertFalse(core.matches(['a.example'],['a.example','b.example']))
        self.assertEqual(core.repo('https://github.com/org/site.git'),'https://github.com/org/site.git')
        for bad in ['file:///etc','https://github.com@localhost/a/b','https://github.com/a/../b','-c x']:
            with self.assertRaises(ValueError): core.repo(bad)
```

Run `python3 -m unittest ops.test_inputs -v`; expect `core.matches` absent.

**GREEN.** **Append to** `ops/core.py`:

```python
def matches(actual,expected):
    return {n.rstrip('.').lower() for n in actual} == set(expected)


def repo(value):
    if not re.fullmatch(r'https://github[.]com/[A-Za-z0-9_-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*',value) or len(value)>250:
        raise ValueError('use a public github.com HTTPS repository')
    return value
```


**Verify.** `python3 -m unittest ops.test_inputs -v` → `Ran 1 test`, `OK`. Also run `python3 -m unittest discover -s ops -p "test_*.py"` after every core slice; expect `OK`.

**Commit after green:**

```bash
git add -- ops/core.py ops/test_inputs.py && git commit -m "feat(validation): constrain repo URLs and require exact delegation"
```

### 6. Verify at the parent, then provision identical authoritative answers on both servers

**RED.** On the lab origin create `ops/test_dnsops.py` using the block below **before** adding the adapter. Run `PYTHONPATH=ops python3 -m unittest ops.test_dnsops -v`; expect missing `dnsops`. **Create** `ops/test_dnsops.py`:

```python
import unittest
from unittest.mock import patch
import dns.message
from dnsops import referral

class Referral(unittest.TestCase):
    def test_recursive_or_empty_answer_cannot_prove_ownership(self):
        reply=dns.message.make_response(dns.message.make_query('mine.test','NS'))
        with patch('dnsops.dns.query.tcp',return_value=reply), self.assertRaisesRegex(ValueError,'delegation pending'):
            referral({'id':'one','name':'mine.test'},{'suffix':'edge.test','parents':{'test':['192.0.2.1']},'ns_ipv4':['192.0.2.2','192.0.2.3'],'dns':[['primary','x'],['secondary','y']]})
```


**GREEN.** **Create** `ops/dnsops.py`:

```python
import ipaddress
import json
import urllib.error
import urllib.request
import dns.flags
import dns.message
import dns.query
import dns.rdatatype
import dns.rcode
from core import matches, servers


def referral(site,cfg):
    name=site['name']
    want=servers(site,cfg['suffix'])
    parent_ips=cfg['parents'][name.split('.',1)[1]]
    if not parent_ips or len(set(cfg['ns_ipv4']))!=2 or len(cfg['dns'])!=2 or cfg['dns'][0][0]==cfg['dns'][1][0]: raise ValueError('invalid DNS inventory')
    for ip in parent_ips:
        q=dns.message.make_query(name,'NS'); q.flags &= ~dns.flags.RD
        r=dns.query.tcp(q, str(ipaddress.IPv4Address(ip)), timeout=4)
        found=[str(rr.target) for rs in r.authority if str(rs.name)==name+'.' and rs.rdtype==dns.rdatatype.NS for rr in rs]
        if r.rcode()!=dns.rcode.NOERROR or not matches(found,want): raise ValueError('delegation pending at parent')


def api(endpoint,path,payload=None):
    url,key=endpoint
    req=urllib.request.Request(url.rstrip('/')+'/api/v1/servers/localhost/zones'+path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={'X-API-Key':key,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=6) as res: return json.load(res)


def provision(site,cfg):
    referral(site,cfg)
    fq=site['name']+'.'; ns=servers(site,cfg['suffix']); ip=str(ipaddress.IPv4Address(cfg['origin']))
    for ep in cfg['dns']:
        try: z=api(ep,'/'+fq)
        except urllib.error.HTTPError as e:
            if e.code!=404: raise
            def rr(kind,values): return {'name':fq,'type':kind,'ttl':300,'records':[{'content':v,'disabled':False} for v in values]}
            soa=ns[0]+'. hostmaster.'+cfg['suffix']+'. 1 3600 600 604800 300'
            api(ep,'',{'name':fq,'kind':'Native','nameservers':[],
                'rrsets':[rr('SOA',[soa]),rr('NS',[n+'.' for n in ns]),rr('A',[ip])]})
            z=api(ep,'/'+fq)
        records=lambda t: [r['content'] for rs in z['rrsets'] if rs['name']==fq and rs['type']==t for r in rs['records'] if not r.get('disabled')]
        if not matches(records('NS'),ns) or records('A')!=[ip]: raise ValueError('DNS conflict: operator review required')
    for host in cfg['ns_ipv4']:
        for kind,expected in [('NS',ns),('A',[ip])]:
            r=dns.query.tcp(dns.message.make_query(fq,kind),host,timeout=4)
            values=[v.to_text() for rs in r.answer if str(rs.name)==fq and rs.rdtype==dns.rdatatype.from_text(kind) for v in rs]
            if not (r.flags & dns.flags.AA) or not matches(values,expected): raise ValueError('authoritative publication pending')
```


**Verify.** `PYTHONPATH=ops python3 -m unittest ops.test_dnsops -v` → `OK`. Final real DNS gate is mandatory: this test covers rejection, not PowerDNS compatibility. Include `ops/test_dnsops.py` in this commit.

**Commit after green:**

```bash
git add -- ops/dnsops.py ops/test_dnsops.py && git commit -m "feat(dns): prove registrar delegation and verify both authorities"
```

### 7. Install restricted OS accounts from public keys only

**RED.** Create `ops/test_accounts.py` first. `PYTHONPATH=ops python3 -m unittest ops.test_accounts` → missing adapter. **Create** `ops/test_accounts.py`:

```python
import unittest,base64
from accounts import keyline

class Keys(unittest.TestCase):
    def test_only_public_ed25519(self):
        blob=bytes.fromhex('0000000b')+b'ssh-ed25519'+bytes.fromhex('00000020')+bytes(32)
        key='ssh-ed25519 '+base64.b64encode(blob).decode()
        self.assertEqual(keyline(key),key+'\n')
        for v in [key+'\ncommand=x','ssh-rsa xxx','ssh-ed25519 AA==']:
            with self.assertRaises(ValueError): keyline(v)
```


**GREEN.** **Create** `ops/accounts.py`:

```python
import base64
import os
import pwd
import subprocess
from pathlib import Path
from core import admin, username

KEYS=Path('/etc/ssh/odb-keys')

def keyline(text):
    fields=text.split()
    if len(fields)!=2 or fields[0]!='ssh-ed25519': raise ValueError('paste key type and public blob only')
    try: raw=base64.b64decode(fields[1],validate=True)
    except ValueError: raise ValueError('invalid public key') from None
    if len(raw)!=51 or raw[:19]!=bytes.fromhex('0000000b')+b'ssh-ed25519'+bytes.fromhex('00000020'): raise ValueError('invalid Ed25519 key')
    return ' '.join(fields)+'\n'


def create(db,actor,name,key):
    admin(db,actor); username(name); line=keyline(key)
    try: pwd.getpwnam(name)
    except KeyError: pass
    else: raise ValueError('OS account already exists')
    subprocess.run(['/usr/sbin/useradd','--no-create-home','--home-dir','/var/empty','--shell','/bin/sh','-G','odb-members',name],check=True)
    # No existing account is adopted. Fail closed on partial failure; reconcile manually.
    subprocess.run(['/usr/sbin/setquota','-u',name,'0','1048576','0','65536','/srv/opendevbase'],check=True)
    with (KEYS/name).open('x') as f: f.write(line)
    os.chmod(KEYS/name,0o644)
    with db: db.execute('INSERT INTO users VALUES(?,?)',(name,'user'))
```


**Verify.** `PYTHONPATH=ops python3 -m unittest ops.test_accounts` → `OK`. The admin account-creation acceptance test is in task 17.

**Commit after green:**

```bash
git add -- ops/accounts.py ops/test_accounts.py && git commit -m "feat(accounts): create restricted Linux tenants with validated keys"
```

### 8. Define the runtime isolation and conventional Node start contract

**RED.** Write `ops/test-units.sh` first (will check the socket units in the next slice too). `bash ops/test-units.sh app` → missing service file.

```bash
set -eu
case "$1" in
app) grep -Fxq 'PrivateNetwork=yes' ops/odb-app@.service; grep -Fxq 'DynamicUser=yes' ops/odb-app@.service; grep -Fxq 'ProtectSystem=strict' ops/odb-app@.service ;;
proxy) grep -Fxq 'SocketMode=0660' ops/odb-web@.socket; grep -Fxq 'JoinsNamespaceOf=odb-app@%i.service' ops/odb-web@.service ;;
esac
echo "$1 isolation contract OK"
```


**GREEN.** Create `ops/odb-app@.service`:

```ini
[Unit]
Description=OpenDevBase Node release %i

[Service]
Environment=PORT=3000 HOST=127.0.0.1 NODE_ENV=production HOME=/tmp
DynamicUser=yes
RootDirectory=/opt/opendevbase/runtime
BindReadOnlyPaths=/var/lib/opendevbase/mounts/%i:/app
WorkingDirectory=/app
PrivateNetwork=yes
ProtectProc=invisible
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
NoNewPrivileges=yes
CapabilityBoundingSet=
RestrictSUIDSGID=yes
RestrictAddressFamilies=AF_INET AF_UNIX
TemporaryFileSystem=/tmp:size=64M,mode=1777
MemoryMax=384M
CPUQuota=100%
TasksMax=96
UMask=0077
ExecStart=/usr/bin/npm start --offline
Restart=on-failure
RestartSec=2
[Install]
WantedBy=multi-user.target
```


**Verify.** `bash ops/test-units.sh app` → `app isolation contract OK`. Runtime acceptance must additionally prove two apps can use port 3000 without sharing a network namespace.

**Commit after green:**

```bash
git add -- ops/odb-app@.service ops/test-units.sh && git commit -m "feat(runtime): isolate Node processes per release"
```

### 9. Bridge one root-owned Unix socket to the isolated Node listener

**RED.** `bash ops/test-units.sh proxy` → missing socket file.

**GREEN.** `ops/odb-web@.socket` (new):

```ini
[Unit]
Description=Site HTTP socket %i
[Socket]
ListenStream=/run/odb-sites/%i.sock
SocketUser=root
SocketGroup=caddy
SocketMode=0660
DirectoryMode=0755
RemoveOnStop=yes
[Install]
WantedBy=sockets.target
```

`ops/odb-web@.service` (new):

```ini
[Unit]
Description=HTTP bridge %i
Requires=odb-app@%i.service
After=odb-app@%i.service
PartOf=odb-app@%i.service
JoinsNamespaceOf=odb-app@%i.service
[Service]
PrivateNetwork=yes
DynamicUser=yes
NoNewPrivileges=yes
ProtectHome=yes
ProtectSystem=strict
ExecStart=/usr/lib/systemd/systemd-socket-proxyd 127.0.0.1:3000
```


**Verify.** `bash ops/test-units.sh proxy` → `proxy isolation contract OK`. Only systemd creates this listener; the tenant cannot substitute a path or choose a host port.

**Commit after green:**

```bash
git add -- ops/odb-web@.socket ops/odb-web@.service && git commit -m "feat(proxy): route a protected socket into each site namespace"
```

### 10. Build each checkout as its owner, never as root

**RED.** **Create** `ops/test_deploy.py`:

```python
import unittest
from deploy import build_args
from pathlib import Path

class Build(unittest.TestCase):
    def test_untrusted_build_is_not_root_or_on_host_rootfs(self):
        a=build_args('odb-ada',Path('/srv/example'),'https://github.com/org/site','203.0.113.2')
        for p in ['User=odb-ada','RootDirectory=/opt/opendevbase/runtime','NoNewPrivileges=yes','IPAddressDeny=169.254.0.0/16']:
            self.assertIn(p,a)
        self.assertEqual(a[-1],'https://github.com/org/site')
```

`PYTHONPATH=ops python3 -m unittest ops.test_deploy` → missing `deploy`.

**GREEN.** **Create** `ops/deploy.py`:

```python
import fcntl
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import time
import uuid
from core import owned, repo
from dnsops import referral

BASE=Path('/srv/opendevbase/users')
MOUNTS=Path('/var/lib/opendevbase/mounts')
VHOSTS=Path('/etc/caddy/odb-sites')

def build_args(user,path,url,origin):
    props=['User='+user,'RootDirectory=/opt/opendevbase/runtime','BindPaths='+str(path)+':/app','WorkingDirectory=/app',
        'ProtectSystem=strict','ReadWritePaths=/app','NoNewPrivileges=yes','PrivateDevices=yes','PrivateTmp=yes','ProtectHome=yes','ProtectProc=invisible',
        'CapabilityBoundingSet=','RestrictSUIDSGID=yes','RestrictAddressFamilies=AF_INET AF_UNIX',
        'TemporaryFileSystem=/tmp:size=192M,mode=1777','MemoryMax=640M','TasksMax=96','CPUQuota=100%','RuntimeMaxSec=180','UMask=0022']
    props += ['IPAddressDeny='+x for x in ['localhost','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','169.254.0.0/16','100.64.0.0/10',origin+'/32']]
    return ['/usr/bin/systemd-run','--quiet','--collect','--wait','--pipe','--setenv=HOME=/tmp','--setenv=GIT_TERMINAL_PROMPT=0',
        *[v for prop in props for v in ('-p',prop)],'/bin/sh','-ec',
        'git -c protocol.allow=never -c protocol.https.allow=always -c http.followRedirects=false -c core.hooksPath=/dev/null clone --depth 1 --no-recurse-submodules -- "$1" . && if test -f package-lock.json; then npm ci --no-audit --no-fund; fi && test -f package.json',
        'odb-build',url]


def run(*args):
    subprocess.run(list(args),check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=210)


def prepare(site,url,origin):
    repo(url)
    user=site['owner'] if site['owner']!='root' else 'odb-buildroot'
    path=BASE/site['owner']/site['name']; path.mkdir(parents=True,exist_ok=True)
    # BASE is 0700. Inside the per-user bind mount only this user's tree is visible.
    os.chmod(path.parent,0o755); os.chmod(path,0o755)
    release=uuid.uuid4().hex; tree=path/release; tree.mkdir(mode=0o755)
    uid=pwd.getpwnam(user); os.chown(tree,uid.pw_uid,uid.pw_gid); os.chmod(tree,0o755)
    try:
        run(*build_args(user,tree,url,origin)); (MOUNTS/release).symlink_to(tree)
    except BaseException:
        shutil.rmtree(tree); raise
    return release
```


**Verify.** `PYTHONPATH=ops python3 -m unittest ops.test_deploy` → `OK`. `package-lock.json` is required for npm-installed dependencies; without it the project must run from committed files alone. Quotas, cgroup egress filtering and the disposable runtime root are **mandatory** prerequisites, not tenant-controlled settings.

**Commit after green:**

```bash
git add -- ops/deploy.py ops/test_deploy.py && git commit -m "feat(deploy): clone and install within an unprivileged build root"
```

### 10b. Probe the candidate before switching traffic; retire only the old release

**RED.** Append the test below **inside `Build` at EOF** in `ops/test_deploy.py`. Run `PYTHONPATH=ops python3 -m unittest ops.test_deploy` → missing `deploy.deploy`.

```python
    def test_dns_gate_precedes_any_process(self):
        from unittest.mock import patch
        from deploy import deploy
        with patch('deploy.owned',return_value={'live':0}), patch('deploy.prepare') as build:
            with self.assertRaisesRegex(ValueError,'activate DNS first'): deploy(None,'odb-ada','id','url',{})
            build.assert_not_called()
```


**GREEN.** **Append to** `ops/deploy.py`:

```python
def retire(site,r):
    if not r: return
    for action,unit in [('disable','odb-app@'+r+'.service'),('disable','odb-web@'+r+'.socket'),('stop','odb-web@'+r+'.socket'),('stop','odb-web@'+r+'.service'),('stop','odb-app@'+r+'.service')]:
        subprocess.run(['/usr/bin/systemctl',action,unit],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    for unit in ('odb-web@'+r+'.socket','odb-web@'+r+'.service','odb-app@'+r+'.service'):
        status=subprocess.check_output(['/usr/bin/systemctl','show','-p','ActiveState','--value',unit],text=True).strip()
        if status not in ('inactive','failed'): raise RuntimeError('release still in use; operator cleanup required')
    (MOUNTS/r).unlink(missing_ok=True)
    shutil.rmtree(BASE/site['owner']/site['name']/r,ignore_errors=True)


def deploy(db,actor,sid,url,cfg):
    site=owned(db,actor,sid)
    if not site['live']: raise ValueError('activate DNS first')
    referral(site,cfg)
    # UUID from the database, not a raw path component from the request.
    with open('/var/lib/opendevbase/'+site['id']+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        site=owned(db,actor,sid); r=prepare(site,url,cfg['origin'])
        conf=VHOSTS/(site['name']+'.caddy'); previous=conf.read_bytes() if conf.exists() else None
        switched=False
        try:
            run('/usr/bin/systemctl','enable','--now','odb-app@'+r+'.service')
            run('/usr/bin/systemctl','enable','--now','odb-web@'+r+'.socket')
            run('/usr/bin/curl','--silent','--fail','--max-time','2','--retry','10','--retry-delay','1','--retry-all-errors','--unix-socket','/run/odb-sites/'+r+'.sock','http://localhost/')
            with open('/var/lib/opendevbase/caddy.lock','a') as gate:
                fcntl.flock(gate,fcntl.LOCK_EX)
                tmp=conf.with_suffix('.tmp'); tmp.write_text(site['name']+' {\n reverse_proxy unix//run/odb-sites/'+r+'.sock\n}\n'); os.chmod(tmp,0o644); tmp.replace(conf)
                try:
                    run('/usr/bin/systemctl','reload','caddy')  # Caddy validates before replacing its live config
                    with db: db.execute('UPDATE sites SET release=? WHERE id=?',(r,sid))
                    switched=True
                except BaseException:
                    if previous is None: conf.unlink(missing_ok=True)
                    else: tmp.write_bytes(previous); os.chmod(tmp,0o644); tmp.replace(conf)
                    run('/usr/bin/systemctl','reload','caddy'); raise
        finally:
            retire(site,site['release'] if switched else r)
    return {'release':r,'url':'https://'+site['name']}
```


**Verify.** `PYTHONPATH=ops python3 -m unittest ops.test_deploy` → 2 passing; final broken-repo test must demonstrate the old site still serves.

**Commit after green:**

```bash
git add -- ops/deploy.py ops/test_deploy.py && git commit -m "feat(releases): promote only healthy site releases"
```

### 11. Route a small authenticated command vocabulary through the broker

**RED.** **Create** `ops/test_broker.py`:

```python
import unittest
from broker import rpc
from core import connect,issue
import time

class Boundary(unittest.TestCase):
    def test_tenant_cannot_claim_admin_even_with_forged_fields(self):
        db=connect(':memory:'); db.execute("insert into users values('odb-t','user')")
        t=issue(db,'odb-t','session',int(time.time()))
        with self.assertRaises(PermissionError): rpc(db,{},dict(token=t,op='role',actor='root',args={'name':'odb-t','role':'admin'}))
```

`PYTHONPATH=ops python3 -m unittest ops.test_broker` → missing broker.

**GREEN.** **Create** `ops/broker.py`:

```python
#!/usr/bin/python3
import json
import os
import pwd
import subprocess
import sys
import syslog
import time
from pathlib import Path
from accounts import create
from core import admin, change, connect, digest, issue, owned, principal, redeem, reserve, role, servers
from deploy import deploy
from dnsops import provision

STATE='/var/lib/opendevbase/state.db'
CFG='/etc/opendevbase/config.json'

def rpc(db,cfg,req):
    now=int(time.time()); op=req['op']; a=req.get('args',{}); token=req.get('token','')
    if op=='login': return {'session':redeem(db,a['ticket'],now)}
    actor=principal(db,token,now); level=role(db,actor)
    if op!='status': syslog.syslog(syslog.LOG_NOTICE,'OpenDevBase actor='+actor+' op='+str(op)[:32].encode('unicode_escape').decode())
    if op=='status':
        sites=[dict(r) for r in db.execute('SELECT * FROM sites WHERE owner=? ORDER BY name',(actor,))]
        for s in sites: s['ns']=servers(s,cfg['suffix'])
        users=[dict(r) for r in db.execute('SELECT name,role FROM users ORDER BY name')] if level=='admin' else []
        return {'actor':actor,'role':level,'users':users,'sites':sites}
    if op=='logout':
        with db: db.execute('DELETE FROM tokens WHERE hash=?',(digest(token),))
    elif op=='create': create(db,actor,a['name'],a['key'])
    elif op=='role':
        change(db,actor,a['name'],a['role'])
        if a['role']=='user': subprocess.run(['/usr/bin/systemctl','stop','odbhost-'+a['name'].replace('-','')+'.slice'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    elif op=='add': reserve(db,actor,a['domain'],cfg['parents'],cfg['suffix'])
    elif op=='activate':
        s=owned(db,actor,a['id'])
        import fcntl
        with open('/var/lib/opendevbase/zone-'+s['name']+'.lock','a') as zone_lock:
            fcntl.flock(zone_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if db.execute('SELECT 1 FROM sites WHERE name=? AND live=1 AND id!=?',(s['name'],s['id'])).fetchone(): raise ValueError('zone already hosted; contact operator')
            provision(s,cfg)
            with db: db.execute('UPDATE sites SET live=1 WHERE id=?',(s['id'],))
    elif op=='deploy': return deploy(db,actor,a['id'],a['repo'],cfg)
    else: raise ValueError('unknown operation')
    return {'ok':True}


def main():
    os.umask(0o077)
    if os.geteuid()!=0: raise PermissionError('root helper only')
    db=connect(STATE); mode=sys.argv[1]; caller=pwd.getpwuid(int(os.environ.get('SUDO_UID','0'))).pw_name
    if mode=='ticket': print(issue(db,caller,'ticket',int(time.time()))); return
    if mode in ('shell','files'):
        role_now=role(db,caller); priv=role_now=='admin'
        args=['/usr/bin/systemd-run','--quiet','--wait','--collect','--service-type=exec','--pty' if mode=='shell' else '--pipe']
        if priv: args+=['--slice=odbhost-'+caller.replace('-','')+'.slice']
        else:
            home=Path('/srv/opendevbase/users')/caller; home.mkdir(exist_ok=True,parents=True); os.chmod(home,0o755)
            for p in ['User='+caller,'RootDirectory=/opt/opendevbase/runtime','BindReadOnlyPaths='+str(home)+':/sites','WorkingDirectory=/sites','ProtectSystem=strict','ProtectHome=yes','ProtectProc=invisible','PrivateNetwork=yes','PrivateDevices=yes','PrivateTmp=yes','TemporaryFileSystem=/tmp:size=32M,mode=1777','NoNewPrivileges=yes','CapabilityBoundingSet=','MemoryMax=128M','TasksMax=32','RuntimeMaxSec=3600']:
                args+=['-p',p]
        args+=(['/bin/bash','-l'] if mode=='shell' else ['/usr/lib/openssh/sftp-server']+([] if priv else ['-R','-d','/sites']))
        os.execv(args[0],args)
    if mode!='api' or caller!='odb-panel': raise PermissionError('not the panel transport')
    data=sys.stdin.buffer.read(16385)
    if len(data)>16384: raise ValueError('request too large')
    print(json.dumps(rpc(db,json.load(open(CFG)),json.loads(data))))

if __name__=='__main__':
    try: main()
    except Exception as e:
        if len(sys.argv)>1 and sys.argv[1]=='api':
            code=403 if isinstance(e,PermissionError) else 400 if isinstance(e,(ValueError,KeyError)) else 409 if isinstance(e,BlockingIOError) else 503
            allowed={'admin required','invalid ticket','sign in again','activate DNS first','delegation pending at parent','not your site','choose a supported registrable domain','unknown managed account','invalid managed username','invalid role','use a public github.com HTTPS repository','20-site limit','OS account already exists','zone already hosted; contact operator','DNS conflict: operator review required','authoritative publication pending','paste key type and public blob only','invalid Ed25519 key'}
            msg=str(e) if str(e) in allowed else 'request failed; check host services or retry'
            print(json.dumps({'error':msg,'code':code}))
            syslog.syslog(syslog.LOG_WARNING,'OpenDevBase failure: '+type(e).__name__)
        else: sys.exit('OpenDevBase: access or operation denied')
```


**Verify.** `PYTHONPATH=ops python3 -m unittest ops.test_broker -v` → `OK`. No web operation starts a host shell. A privileged human session uses the independent SSH path.

**Commit after green:**

```bash
git add -- ops/broker.py ops/test_broker.py && git commit -m "feat(broker): enforce live role and ownership checks per action"
```

### 12. Expose only the same-origin browser API; keep sessions out of JavaScript

**RED.** Create `server/panel.test.js`:

```js
import test from 'node:test';
import assert from 'node:assert/strict';
import { makePanel } from './panel.js';
const origin = 'https://panel.example.test';
const headers = { origin, 'x-odb-panel': '1' };
const secret = 'x'.repeat(43);
test('cross-origin POST cannot reach the broker', async (t) => {
  const app = makePanel(origin, () => assert.fail('broker called'));
  t.after(() => app.close());
  const res = await app.inject({method:'POST',url:'/api/panel',headers:{...headers,origin:'https://other.test'},payload:{op:'create'}});
  assert.equal(res.statusCode, 403);
});
test('ticket exchange sets a host-only HttpOnly cookie, never returns the secret', async (t) => {
  const app = makePanel(origin, async () => ({ session:secret })); t.after(() => app.close());
  const res = await app.inject({method:'POST',url:'/api/panel',headers,payload:{op:'login',args:{ticket:'sample'}}});
  assert.equal(res.statusCode,200); assert.match(res.headers['set-cookie'], /HttpOnly/);
  assert.match(res.headers['set-cookie'], /SameSite=Strict/); assert.match(res.headers['set-cookie'], /Secure/);
  assert.ok(!res.body.includes(secret));
});
```

`node --test server/panel.test.js` → missing `./panel.js`.

**GREEN.** Create `server/panel.js`:

```js
import Fastify from 'fastify';
import { execFile } from 'node:child_process';
const ops = new Set(['login','logout','status','create','role','add','activate','deploy']);
const flags = '; Path=/; HttpOnly; Secure; SameSite=Strict';
function callBroker(request) {
  return new Promise((resolve,reject) => {
    const p=execFile('/usr/bin/sudo',['-n','--','/opt/opendevbase/ops/broker.py','api'],
      {timeout:260000,maxBuffer:131072}, (err,out) => {
        if (err) return reject(new Error('broker unavailable'));
        try { resolve(JSON.parse(out)); } catch { reject(new Error('invalid broker response')); }
      });
    p.stdin.on('error',()=>{}); p.stdin.end(JSON.stringify(request));
  });
}
export function makePanel(origin, broker=callBroker) {
  const app=Fastify({logger:false, bodyLimit:8192}); let inflight=0;
  app.get('/api/health', async () => ({status:'ok',time:new Date().toISOString()}));
  app.post('/api/panel',async (req,reply) => {
    reply.header('Cache-Control','no-store');
    if (req.headers.origin!==origin || req.headers['x-odb-panel']!=='1') return reply.code(403).send({error:'origin rejected'});
    const {op,args={}}=req.body??{};
    if (!ops.has(op) || !args || Array.isArray(args) || typeof args!=='object') return reply.code(400).send({error:'invalid operation'});
    const token=/(?:^|;\s*)__Host-odb=([A-Za-z0-9_-]{43})(?:;|$)/.exec(req.headers.cookie??'')?.[1]??'';
    if (!token && op!=='login') return reply.code(401).send({error:'sign in first'});
    if (inflight>=16) return reply.code(429).send({error:'busy; retry'});
    inflight++;
    try {
      const result=await broker({op,args,token});
      if (result.error) return reply.code([400,403,409,503].includes(result.code)?result.code:503).send({error:result.error});
      if (op==='login') {
        if (!/^[A-Za-z0-9_-]{43}$/.test(result.session)) throw new Error();
        reply.header('Set-Cookie','__Host-odb='+result.session+flags+'; Max-Age=28800'); return {ok:true};
      }
      if (op==='logout') reply.header('Set-Cookie','__Host-odb='+flags+'; Max-Age=0');
      return result;
    } catch { return reply.code(503).send({error:'broker unavailable'}); }
    finally { inflight--; }
  }); return app;
}
```

Create `server/panel-main.js`:

```js
import { makePanel } from './panel.js';
const origin = new URL(process.env.ODB_ORIGIN);
if (origin.protocol !== 'https:') throw new Error('ODB_ORIGIN must use HTTPS');
const app=makePanel(origin.origin);
for (const sig of ['SIGINT','SIGTERM']) process.once(sig,()=>app.close());
await app.listen({host:'127.0.0.1',port:3100});
```


**Verify.** `node --test server/panel.test.js` → 2 pass; `node --check server/panel-main.js` → exit 0. Do not register this API on the CORS-enabled development backend.

**Commit after green:**

```bash
git add -- server/panel.js server/panel-main.js server/panel.test.js && git commit -m "feat(panel): add session-cookie API on a private listener"
```

### 13. Show sign-in, roles, NS instructions and deploy controls in Angular

**RED.** Create `src/app/panel.spec.ts` first:

```typescript
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { Panel } from './panel';

it('shows exactly the nameservers returned for this account, never tenant admin controls', async () => {
  TestBed.configureTestingModule({imports:[Panel],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(Panel); f.componentInstance.refresh();
  const h=TestBed.inject(HttpTestingController); const r=h.expectOne('/api/panel');
  expect(r.request.body.op).toBe('status');
  r.flush({actor:'odb-ada',role:'user',users:[],sites:[{id:'xyz',name:'one.test',live:0,release:null,ns:['xyz.a.test','xyz.b.test']}]});
  await f.whenStable(); f.detectChanges(); const el=f.nativeElement as HTMLElement;
  expect(el.textContent).toContain('xyz.a.test'); expect(el.textContent).toContain('xyz.b.test');
  expect(el.textContent).not.toContain('Create account'); h.verify();
});
```

`npm test -- --watch=false --include=src/app/panel.spec.ts` → cannot resolve `./panel`.

**GREEN.** Create `src/app/panel.ts`:

```typescript
import { Component, inject, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { finalize } from 'rxjs';
interface State {
  actor:string; role:'admin'|'user'; users:{name:string;role:string}[];
  sites:{id:string;name:string;ns:string[];live:number;release:string|null}[];
}
@Component({selector:'odb-panel',templateUrl:'./panel.html'})
export class Panel {
  private http=inject(HttpClient);
  state=signal<State|null>(null); busy=signal(false); notice=signal('');
  private request<T>(op:string,args:Record<string,string>) {
    return this.http.post<T>('/api/panel',{op,args},{headers:{'X-ODB-Panel':'1'}});
  }
  private error=(e:HttpErrorResponse)=>{ this.notice.set(e.error?.error || 'Panel unavailable'); if(e.status===401||e.status===403)this.state.set(null); };
  refresh() { this.request<State>('status',{}).subscribe({next:s=>this.state.set(s),error:this.error}); }
  act(op:string,args:Record<string,string>={}) {
    if(this.busy())return;
    this.busy.set(true); this.notice.set('Working…');
    this.request<{url?:string}>(op,args).pipe(finalize(()=>this.busy.set(false))).subscribe({
      next:r=>{ this.notice.set(r.url?'Published: '+r.url:'Done'); if(op==='logout')this.state.set(null); else this.refresh(); },error:this.error});
  }
}
```

Create `src/app/panel.html`:

```html
<section aria-label="Hosting panel">
  <p role="status">{{notice()}}</p>
  <fieldset [disabled]="busy()">
    @if (state(); as s) {
      <legend>{{s.actor}} · {{s.role}}</legend><button (click)="act('logout')">Sign out</button>
      <h2>Domains</h2><label>Domain <input #domain placeholder="example.com"></label>
      <button (click)="act('add',{domain:domain.value})">Add domain</button>
      @for (site of s.sites; track site.id) {
        <article><h3>{{site.name}}</h3><p>Set these nameservers at your registrar:</p>
          <ul>@for (ns of site.ns; track ns) { <li><code>{{ns}}</code></li> }</ul>
          @if (!site.live) { <button (click)="act('activate',{id:site.id})">Check delegation</button> }
          @else { <p>DNS active</p><label>Public GitHub HTTPS URL <input #repo type="url"></label>
            <button (click)="act('deploy',{id:site.id,repo:repo.value})">Deploy from Git</button> }
          @if (site.release) { <p>Published: <a [href]="'https://'+site.name">{{site.name}}</a></p> }
        </article>
      }
      @if (s.role==='admin') {
        <h2>Accounts</h2><label>Username <input #name placeholder="odb-alice"></label>
        <label>Ed25519 public key (type and blob) <input #key></label>
        <button (click)="act('create',{name:name.value,key:key.value})">Create account</button>
        @for (u of s.users; track u.name) {
          <p>{{u.name}} · {{u.role}} <select #role aria-label="New role" [value]="u.role"><option>user</option><option>admin</option></select>
          <button (click)="act('role',{name:u.name,role:role.value})">Apply role</button></p>
        }
        <h2>Host access</h2><p>Admin grants full Ubuntu root access. Use the hosting server’s SSH address in place of HOST:</p>
        @if (s.actor==='root') { <p>Use <code>sudo -i</code> in your authenticated Ubuntu console. Root SSH login need not be enabled.</p> }
        @else { <pre>ssh -t {{s.actor}}&#64;HOST odb-shell
sftp -s odb-files {{s.actor}}&#64;HOST</pre> }
      }
    } @else {
      <legend>Sign in to OpenDevBase</legend><p>Run <code>ssh USER&#64;HOST odb-login</code> or, from the Ubuntu admin console, <code>sudo odb-login</code>. Paste the one-time ticket within 60 seconds.</p>
      <label>Ticket <input #ticket type="password" autocomplete="off"></label>
      <button (click)="act('login',{ticket:ticket.value}); ticket.value=''">Sign in</button>
      <button (click)="refresh()">Resume session</button>
    }
  </fieldset>
</section>
```


**Verify.** `npm test -- --watch=false --include=src/app/panel.spec.ts` → 1 passing test; no admin UI visible for a user. HTTP authorization remains authoritative.

**Commit after green:**

```bash
git add -- src/app/panel.ts src/app/panel.html src/app/panel.spec.ts && git commit -m "feat(ui): give tenants and administrators role-specific controls"
```

### 13b. Mount the panel without breaking the existing health card

**RED.** In `src/app/app.spec.ts`, immediately after `expect(compiled.textContent).toContain('Connected');` insert `expect(compiled.querySelector('odb-panel')?.textContent).toContain('Sign in to OpenDevBase');`. `npm test -- --watch=false --include=src/app/app.spec.ts` → title test fails on missing panel.

**GREEN.** In `src/app/app.ts`, replace the unique `imports: [],` with `imports: [Panel],` and replace `import { ApiService } from './api.service';` with that same line followed by `import { Panel } from './panel';`. In `src/app/app.html` replace the unique `</main>` with `<odb-panel></odb-panel>` then a newline and `</main>`.

**Verify.** `npm test -- --watch=false` → 3 tests pass; `npm run build` → bundle at `dist/OpenDevBase/browser/` (verify `index.html` before install).

**Commit after green:**

```bash
git add -- src/app/app.ts src/app/app.html src/app/app.spec.ts && git commit -m "feat(ui): mount the hosting panel in the existing app"
```

### 14. Separate SSH, sudo and web identities

**RED.** On the disposable VM with an unmodified OpenSSH install run `sshd -T -C user=odb-probe,host=localhost,addr=127.0.0.1 | grep -Fx "forcecommand /usr/local/sbin/odb-ssh"`; expect no match before install. Keep the current root console open throughout. At global scope require `PermitUserEnvironment no` and no unsafe `AcceptEnv` entries (in particular no `PATH`, `LD_*`, `BASH_ENV` or `PYTHON*`); do not place global-only options inside `Match`.

**GREEN.** New `ops/odb-ssh`:

```bash
#!/bin/sh
set -eu
case "${SSH_ORIGINAL_COMMAND-}" in
  odb-login) mode=ticket ;;
  odb-shell) mode=shell ;;
  odb-files) mode=files ;;
  *) printf '%s\n' 'Use odb-login, odb-shell, or odb-files.' >&2; exit 1 ;;
esac
exec /usr/bin/sudo -n -- /opt/opendevbase/ops/broker.py "$mode"
```

New `ops/odb-login` (intended **only** for UID 0 on the Ubuntu console or a normal Ubuntu sudo administrator; never grant this launcher to the tenant group):

```bash
#!/bin/sh
[ "$(id -u)" = 0 ] || exit 1
unset SUDO_UID SUDO_USER SUDO_GID
exec /opt/opendevbase/ops/broker.py ticket
```

New `ops/60-opendevbase.conf`:

```text
Match Group odb-members
    AuthenticationMethods publickey
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    AuthorizedKeysFile /etc/ssh/odb-keys/%u
    ForceCommand /usr/local/sbin/odb-ssh
    DisableForwarding yes
    PermitUserRC no
Match all
```

New `ops/opendevbase.sudoers`:

```text
Defaults:%odb-members env_reset,!setenv,!use_pty
Defaults:odb-panel env_reset,!setenv,!use_pty
%odb-members ALL=(root) NOPASSWD: /opt/opendevbase/ops/broker.py ticket, /opt/opendevbase/ops/broker.py files, /opt/opendevbase/ops/broker.py shell
odb-panel ALL=(root) NOPASSWD: /opt/opendevbase/ops/broker.py api
```


**Verify.** `sh -n ops/odb-login && sh -n ops/odb-ssh && sudo visudo -cf ops/opendevbase.sudoers` → `parsed OK`. After task 16 repeat `sshd -T` with an **actual group member**, not a fictitious probe; expect `forcecommand /usr/local/sbin/odb-ssh`, `disableforwarding yes`, `authorizedkeysfile /etc/ssh/odb-keys/%u`. Never reload failed sshd config.

**Commit after green:**

```bash
git add -- ops/odb-login ops/odb-ssh ops/60-opendevbase.conf ops/opendevbase.sudoers && git commit -m "feat(ssh): restrict tenant logins to identity-checked channels"
```

### 15. Package the production entry points independently of the dev server

**RED.** On the fresh VM, `systemctl cat odb-panel.service` → unit not found. First create `ops/test-package.sh`:

```bash
set -eu
grep -Fxq 'User=odb-panel' ops/odb-panel.service
grep -Fxq 'ExecStart=/usr/bin/node /opt/opendevbase/server/panel-main.js' ops/odb-panel.service
grep -Fq 'reverse_proxy 127.0.0.1:3100' ops/Caddyfile
echo 'production wiring OK' 
```

`bash ops/test-package.sh` → missing unit.

**GREEN.** New `ops/odb-panel.service`:

```ini
[Unit]
Description=OpenDevBase browser API
After=network.target
[Service]
User=odb-panel
Group=odb-panel
WorkingDirectory=/opt/opendevbase/server
EnvironmentFile=/etc/opendevbase/panel.env
ExecStart=/usr/bin/node /opt/opendevbase/server/panel-main.js
Restart=on-failure
PrivateTmp=yes
UMask=0077
[Install]
WantedBy=multi-user.target
```

New `ops/Caddyfile`:

```text
{
    admin unix//run/odb-caddy/admin.sock
}
{$ODB_PANEL_HOST} {
    header Referrer-Policy no-referrer
    header X-Content-Type-Options nosniff
    header X-Frame-Options DENY
    handle /api/* {
        reverse_proxy 127.0.0.1:3100
    }
    handle {
        root * /var/www/opendevbase
        file_server
    }
}
import /etc/caddy/odb-sites/*.caddy
```

New `ops/caddy-override.conf`:

```ini
[Service]
EnvironmentFile=/etc/opendevbase/panel.env
RuntimeDirectory=odb-caddy
RuntimeDirectoryMode=0700
ExecReload=
ExecReload=/usr/bin/caddy reload --config /etc/caddy/Caddyfile --address unix//run/odb-caddy/admin.sock
```


**Verify.** `bash ops/test-package.sh` → `production wiring OK`. Do not add `NoNewPrivileges=yes` to the **panel** unit while its transport is fixed sudo; it would disable that transport. The site units do have it.

**Commit after green:**

```bash
git add -- ops/odb-panel.service ops/Caddyfile ops/caddy-override.conf ops/test-package.sh && git commit -m "feat(packaging): separate HTTPS production panel from dev CORS server"
```

### 16a. Authoritative DNS lab setup (one short configuration edit per DNS host)

Files on **each dedicated DNS host**: `/etc/powerdns/pdns.d/odb.conf`, `/var/lib/powerdns/odb.sqlite3`. Use Ubuntu packages `pdns-server` and `pdns-backend-sqlite3`. Install from Ubuntu repositories on clean hosts, not a machine already serving zones. Each endpoint has its own long random API key. Publish only authoritative TCP/UDP 53. Keep API traffic on loopback or an authenticated encrypted private link (e.g. WireGuard); do not open 8081 on public interfaces. If a DNS provider supplies these two PowerDNS endpoints, skip provisioning but still run the readback gates.

```bash
sudo apt-get update && sudo apt-get install -y pdns-server pdns-backend-sqlite3 sqlite3 dnsutils
# Root shell on the DNS host; supply real private interface and public DNS addresses.
: "${VPN_IP:?private address on this DNS host}" "${ORIGIN_VPN_IP:?origin private IP}" "${AUTH_IP:?public authoritative address}"
test ! -e /var/lib/powerdns/odb.sqlite3
schema=$(dpkg -L pdns-backend-sqlite3 | grep '/schema.sqlite3.sql$' | sed -n '1p'); test -s "$schema"
sqlite3 /var/lib/powerdns/odb.sqlite3 < "$schema"
chown pdns:pdns /var/lib/powerdns/odb.sqlite3; chmod 640 /var/lib/powerdns/odb.sqlite3
umask 077
api_key=$(openssl rand -hex 32)
printf '%s\n' 'launch=gsqlite3' 'gsqlite3-database=/var/lib/powerdns/odb.sqlite3' "local-address=$AUTH_IP" 'api=yes' "api-key=$api_key" 'webserver=yes' "webserver-address=$VPN_IP" 'webserver-port=8081' "webserver-allow-from=$ORIGIN_VPN_IP/32,127.0.0.1" > /etc/powerdns/pdns.d/odb.conf
chown root:pdns /etc/powerdns/pdns.d/odb.conf; chmod 640 /etc/powerdns/pdns.d/odb.conf
unset api_key
pdns_server --config=check && systemctl restart pdns && systemctl is-active pdns
```

Expected: configuration validates and `active`. Inspect the package’s enabled `launch`/SQLite snippets first; there must be one effective `gsqlite3` backend pointed at the intended DB, not two. Store keys securely in the origin configuration; do not paste them into Git, tickets or terminal transcripts. `dig @"$AUTH_IP" example.org A +norecurse` must not recursively resolve an unrelated zone. Repeat TCP with `+tcp`.

### 16b. Prepare the Ubuntu origin (installation gate, not application code)

Start from a dedicated, clean host/VM with a separate ext4 filesystem mounted **at `/srv/opendevbase`** with user quotas enabled, cgroups v2/eBPF filtering supported, `UsePAM yes` in sshd, and a maintained Ubuntu-packaged or operator-supported Node runtime at `/usr/bin/node` compatible with the **server** manifest. Angular builds may be copied from the development host. Use a supported Node LTS in the site runtime image; if the Ubuntu `nodejs` version does not meet the chosen site’s `engines`, install and verify the operator’s signed LTS distribution **inside the image** before accepting that site. Do not run unverified bootstrap scripts as root.

```bash
# On the disposable origin, as root, from the reviewed release checkout:
apt-get update && apt-get install -y caddy curl dnsutils debootstrap python3-dnspython git quota openssh-server openssh-sftp-server sudo
mountpoint -q /srv/opendevbase && quotaon -p /srv/opendevbase
# EXPECT: user quota is ON. Stop if not: shared-disk exhaustion is a tenant escape from availability limits.
getent group odb-members >/dev/null || groupadd --system odb-members
id odb-panel >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin odb-panel
id odb-buildroot >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin odb-buildroot
install -d -m 0755 /opt/opendevbase/{ops,server} /etc/opendevbase /etc/ssh/odb-keys /var/empty /etc/caddy/odb-sites /etc/systemd/system/caddy.service.d /var/www/opendevbase
install -d -m 0700 /var/lib/opendevbase /var/lib/opendevbase/mounts /srv/opendevbase/users
setquota -u odb-buildroot 0 1048576 0 65536 /srv/opendevbase
# Build a CLEAN rootfs: never copy the origin's /etc, host keys, sockets or /home into it.
R=/opt/opendevbase/runtime; test ! -d "$R/etc"
debootstrap --variant=minbase --include=ca-certificates,git,nodejs,npm,openssh-sftp-server noble "$R" http://archive.ubuntu.com/ubuntu/
install -d -m 0755 "$R/app" "$R/sites"
# The build namespace blocks loopback/private DNS. Use an operator-approved PUBLIC recursive resolver here.
: "${BUILD_DNS_IPV4:?public recursive resolver}"; rm -f "$R/etc/resolv.conf"; printf 'nameserver %s\n' "$BUILD_DNS_IPV4" > "$R/etc/resolv.conf"
chroot "$R" /usr/bin/node --version; chroot "$R" /usr/bin/npm --version
/usr/bin/node --version; test -x /usr/lib/systemd/systemd-socket-proxyd
```

Expected: real Node/npm versions from the isolated image, executable socket proxy, no secrets in the image. `quotaon -p` **reports**, it does not enable quotas. Gate on actual output. On ARM replace the debootstrap mirror with the Ubuntu ports mirror. Refresh/security-patch the runtime image independently of the host. Before enabling tenant builds, use a disposable systemd unit with the task-10 restrictions and confirm it **cannot** connect to an operator-owned private HTTP canary that is reachable from the host outside the sandbox. Check `journalctl -b` for BPF enforcement warnings; a directive merely appearing in `systemctl show` does not prove enforcement. Stop if the canary is reachable or quotas are not enforced.

### 16c. Configure and stage the release (three independent 2–5 minute edits)

1. Create `/etc/opendevbase/config.json`, owner `root:root` mode `0600`. Shape below; replace **every** example. `parents` is an explicit allowlist of registry suffixes; each value is a nonempty list of independently verified, current authoritative **parent** IPv4 addresses from registry inventory, not recursive resolvers. Restrict v1 to direct children of those suffixes (e.g. `example.co.uk` under `co.uk`). Keep the list current. Choose out-of-bailiwick nameservers. Do not take on a zone with a stale DS, existing mail/MX or other records unless the operator has planned a migration: v1 generates apex A, NS and SOA only.

```json
{"suffix":"edge.operator.example","origin":"192.0.2.20","ns_ipv4":["192.0.2.53","198.51.100.53"],"parents":{"com":["192.0.2.1","198.51.100.1"]},"dns":[["http://10.50.0.1:8081","REPLACE_PRIMARY_KEY"],["http://10.50.0.2:8081","REPLACE_SECONDARY_KEY"]]}
```

2. Set environment and install the exact files. This recipe assumes a release checkout that already has the Angular browser build and a root-owned copy of the two server manifests. It is for a **fresh origin only**. Back up any existing configuration separately and stop rather than clobber it. Do not install from a tenant-controlled checkout as root.

```bash
: "${PANEL_HOST:?real fully-qualified hostname}"
printf 'ODB_ORIGIN=https://%s\nODB_PANEL_HOST=%s\n' "$PANEL_HOST" "$PANEL_HOST" > /etc/opendevbase/panel.env
chmod 0644 /etc/opendevbase/panel.env
install -m 0644 ops/{accounts,core,dnsops,deploy}.py /opt/opendevbase/ops/
install -m 0755 ops/broker.py /opt/opendevbase/ops/broker.py
install -m 0755 ops/odb-{ssh,login} /usr/local/sbin/
install -m 0440 ops/opendevbase.sudoers /etc/sudoers.d/opendevbase
visudo -cf /etc/sudoers.d/opendevbase
install -m 0644 ops/60-opendevbase.conf /etc/ssh/sshd_config.d/
sshd -t && systemctl reload ssh
install -m 0644 server/{package.json,package-lock.json,panel.js,panel-main.js} /opt/opendevbase/server/
npm --prefix /opt/opendevbase/server ci --omit=dev --ignore-scripts
install -m 0644 ops/{odb-app@.service,odb-web@.socket,odb-web@.service,odb-panel.service} /etc/systemd/system/
install -m 0644 ops/caddy-override.conf /etc/systemd/system/caddy.service.d/odb.conf
install -m 0644 ops/Caddyfile /etc/caddy/Caddyfile
test -s dist/OpenDevBase/browser/index.html && cp -R dist/OpenDevBase/browser/. /var/www/opendevbase/
```

3. Activate and probe. Do **not** run `npm run dev` on the origin. Caddy needs its admin socket directory before validation; systemd creates it on service start. Ensure only Caddy can reach it. Do not expose the panel API, Git build network or PowerDNS API to tenants.

```bash
systemctl daemon-reload && systemctl enable --now odb-panel && systemctl restart caddy
systemctl is-active odb-panel caddy
curl -fsS "https://$PANEL_HOST/api/health"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "https://$PANEL_HOST/api/panel" -H 'Content-Type: application/json' -d '{"op":"status"}'
```

Expected: `active` twice; JSON `status:"ok"` with a timestamp; last command `403` (no same-origin header). A health response is **not** evidence that a tenant site deployed.

### 17a. Prove the role and filesystem boundaries (live Ubuntu, about 5 minutes after provisioning)

Files: installed `ops/broker.py`, `ops/60-opendevbase.conf`, `ops/opendevbase.sudoers`, `src/app/panel.html`. Use the **lab** root console and two independent browser profiles; do not share root’s ticket or cookies with a tenant. Do not record tickets in screenshots.

1. From Ubuntu console, run `sudo odb-login`; expect a one-use ticket, not a new password. Paste it at the HTTPS panel and sign in; expect `root · admin`, Accounts and Host access. Reusing that ticket in a private window must fail with `invalid ticket`. Over SSH an existing root login is unnecessary.
2. Create `odb-alice` and `odb-bob`, each with its own disposable public key (first two fields from `ssh-keygen -y -f "$LAB_PRIVATE_KEY"`; keep the private file on its owner’s workstation). Expect each account listed as `user`. Repeat creation: expect rejection, no key replacement. Verify `id odb-alice`, `getent group odb-members`, `quota -u odb-alice`, and `sshd -T -C user=odb-alice,host=localhost,addr=127.0.0.1 | grep -E '^(forcecommand|disableforwarding|authorizedkeysfile) '`. Expect managed group, 1 GiB hard block limit, fixed command, forwarding disabled, and root-controlled key path.
3. `ssh -i "$ALICE_KEY" "odb-alice@$ORIGIN_HOST" odb-login` → Alice’s ticket. Sign in as Alice; expect no account list, create button, or host controls. `ssh -i "$ALICE_KEY" "odb-alice@$ORIGIN_HOST" id` → fixed-command rejection. `sftp -i "$ALICE_KEY" -s odb-files "odb-alice@$ORIGIN_HOST"` → restricted view at `/sites`. `get /etc/shadow` must fail and `/srv/opendevbase/users/odb-bob` must not exist in this view. `ssh -t -i "$ALICE_KEY" "odb-alice@$ORIGIN_HOST" odb-shell`; run `id -u; pwd; test ! -e /var/lib/opendevbase/state.db && echo isolated`; expect nonzero UID, `/sites` and `isolated`. Shell startup must not cd to a host home; verify this, do not infer confinement from a prompt.
4. From root’s panel, promote Alice to `admin`. The old browser session is revoked; obtain a fresh ticket. Her dashboard now shows Accounts. In the step-up SSH shell run `id -u; test -d /etc/ssh && echo host-access`; expect `0` and `host-access`. In the separate SFTP channel `ls /etc/ssh` must succeed. Keep the shell open, demote Alice from root’s panel: the host shell must terminate, a new shell must be confined, and the old browser cookie cannot create accounts. Do not use an existing privileged identity for this test. Root must not appear as an editable account.

### 17b. Publish a real Git website through DNS and HTTPS

Files: create `fixtures/hello/package.json` and `fixtures/hello/server.mjs` as a **sample repository root**. RED (new `fixtures/hello/smoke.mjs` first): `node fixtures/hello/smoke.mjs` should fail before the app exists. This is a future fixture, not an assertion that any public URL already hosts it.

```js
import { spawn } from 'node:child_process';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
const child=spawn(process.execPath,[fileURLToPath(new URL('./server.mjs',import.meta.url))],{env:{...process.env,PORT:'0'},stdio:['ignore','pipe','inherit']});
try {
  const address=await Promise.race([once(child.stdout,'data').then(([b])=>Number(String(b).trim())),once(child,'exit').then(()=>{throw Error('no site startup')})]);
  const r=await fetch('http://127.0.0.1:'+address); assert.equal(await r.text(),'OpenDevBase site online\n'); console.log('fixture HTTP OK');
} finally {child.kill();}
```

GREEN `fixtures/hello/package.json`:

```json
{"name":"odb-hello","private":true,"scripts":{"start":"node server.mjs"}}
```

`fixtures/hello/server.mjs`:

```js
import http from 'node:http';
const server=http.createServer((_req,res)=>{res.writeHead(200,{'Content-Type':'text/plain'});res.end('OpenDevBase site online\n');});
server.listen(Number(process.env.PORT??3000),'127.0.0.1',()=>console.log(server.address().port));
```

Verify `node fixtures/hello/smoke.mjs` → `fixture HTTP OK`. Commit: `git add -- fixtures/hello/package.json fixtures/hello/server.mjs fixtures/hello/smoke.mjs && git commit -m "test(hosting): add a real HTTP deployment fixture"`. On the lab operator’s **separate, approved public test repository**, publish the three fixture files at the repo root, without secrets. No third-party repo or destructive force-push is required. Set `REPO_URL`, `DOMAIN`, `PARENT_IP`, `NS1_IP`, `NS2_IP` and `ORIGIN_IP` to the real lab values. Do not use `example.com` or the provider infrastructure domain.

1. Alice adds `$DOMAIN`; expect a persistent row and exactly two account-specific NS names. Refresh/sign back in: same pair. Add the same name as Bob: **different pair**. Before registrar changes click Check delegation as Alice: `delegation pending at parent`; no public vhost or active DNS row. Use a fresh domain with no DS or previous services. At the registrar choose **custom authoritative nameservers**, not two NS records inside the old zone. Enter *Alice’s* pair. For names under the operator’s external suffix, no child glue at the customer registrar is needed. If the provider suffix itself is in-bailiwick at its registrar, provision its glue there first.
2. Run `dig @"$PARENT_IP" "$DOMAIN" NS +norecurse +noall +authority`. Wait until the **parent** returns Alice’s two names. Click Check delegation; expect `DNS active` for Alice, pending/conflict for Bob. Test both transport protocols on both authorities:

```bash
for ip in "$NS1_IP" "$NS2_IP"; do
  for proto in +tcp +notcp; do
    dig @"$ip" "$DOMAIN" SOA "$proto" +norecurse +comments +answer
    dig @"$ip" "$DOMAIN" NS "$proto" +norecurse +short
    dig @"$ip" "$DOMAIN" A "$proto" +norecurse +short
  done
done
```

Expected: `aa` and a valid SOA, both assigned NS names and only `$ORIGIN_IP` for A. With the second PowerDNS API unavailable, activation must fail without marking the site active; restore it and retry. Existing matching data is reused and conflicting data is **not overwritten**. A failed retry is not proof of DNS propagation.

3. Paste `$REPO_URL` in Alice’s site, Deploy from Git. Expected: a published link; `curl --fail --show-error "https://$DOMAIN/"` returns `OpenDevBase site online`. No `-k`, `--resolve`, fake resolver or hosts-file entry for this public acceptance test. Confirm deployment layout (root console):

```bash
RID=$(python3 -c 'import sqlite3,sys; print(sqlite3.connect("/var/lib/opendevbase/state.db").execute("select release from sites where name=? and owner=?",(sys.argv[1],"odb-alice")).fetchone()[0])' "$DOMAIN")
test -d "/srv/opendevbase/users/odb-alice/$DOMAIN/$RID/.git"
systemctl is-active "odb-app@$RID.service" "odb-web@$RID.socket"
curl -fsS --unix-socket "/run/odb-sites/$RID.sock" http://localhost/
```

Expected: checkout exists under Alice → domain → release, both units active, fixture text. No website process should run as UID 0. `systemctl show "odb-app@$RID.service" -p DynamicUser -p PrivateNetwork -p ProtectSystem` → `yes`, `yes`, `strict`. From Bob’s browser, POST a deploy referring to Alice’s site ID using his own session (browser console on panel origin):

```js
await fetch('/api/panel',{method:'POST',headers:{'Content-Type':'application/json','X-ODB-Panel':'1'},body:JSON.stringify({op:'deploy',args:{id:prompt('Alice site id'),repo:'https://github.com/org/site'}})}).then(r=>r.status)
```

Expected `403`, no deploy or clone. Repeat with `{op:'role',args:{name:'odb-bob',role:'admin'}}`: also `403`. Retry a deployment as Alice using a known **nonexistent** public test repo: expect an error, previous RID still in DB and public HTTPS still returning the previous body. Deploy a second domain on the same host; both apps must bind 3000 in different network namespaces. Reboot the lab origin; both sites, panel sessions within TTL, account roles and checkouts must survive. Verify TLS renewal against a staging issuer in a separate rehearsal to avoid exhausting public CA limits.

### 17c. Regression, recovery and release decision

Run separately, from repo root:

```bash
PYTHONPATH=ops python3 -m unittest discover -s ops -p 'test_*.py' -v
bash ops/test-units.sh app && bash ops/test-units.sh proxy
bash ops/test-package.sh
node --test server/panel.test.js
node fixtures/hello/smoke.mjs
npm test -- --watch=false
npm run build
```

Expected: all Python tests `OK`; both isolation checks and production wiring `OK`; Node transport 2 passes; fixture emits `fixture HTTP OK`; Angular 3 passes and a production bundle. No real OS changes in these automated unit suites. Only the Ubuntu integration checks exercise sudo, SSH, quotas, namespaces, live git clone, real authorities and ACME. **Do not call v1 complete on Windows-only results.**

Before inviting users: snapshot/restore the SQLite DB using SQLite’s backup API, SSH public-key store, `/srv/opendevbase`, both DNS DBs, root-owned configuration, Caddy data and release unit/symlink state as one recovery set. In a disposable recovery clone, check that `sites.release`, `/var/lib/opendevbase/mounts/<release>`, the installed vhost and enabled units agree. A kill between proxy reload and DB commit is not an atomic distributed transaction: freeze deployments, restore the vhost for the committed healthy release, reload Caddy, probe it, **then** remove orphan units/trees. Never auto-delete by glob across customer directories. Roll back the lab by restoring the prior registrar NS/DS, waiting for the parent TTL, then destroying only the tagged VMs and disposable keys. Do not delete domains, accounts or zones on production as cleanup.

## Risks, tradeoffs and open questions

- An OpenDevBase admin is **Ubuntu root-equivalent**, not a content manager. Promotion is a security event. Demotion revokes future authority and tracked interactive units; it cannot undo changes, copied files, new system accounts or persistence created while someone was root. Audit role transitions, restrict management ingress, and rebuild after a hostile administrator. Keep console break-glass access.
- A per-release DynamicUser, clean runtime root, private network, memory/process limits and per-tenant disk quota are deliberate. Never run `git`, `npm ci`, package scripts or deployed JS in the root broker. Shared-kernel isolation is not a hostile-code VM boundary. Use a dedicated VM per tenant before offering anonymous or adversarial hosting. Block sensitive egress in the cloud firewall too; the build jail needs public Git/registry access, the running site does not. Private repositories, secrets, external runtime databases and custom build pipelines need separate designs.
- One release assumes a maintenance window for provisioning, no automatic domain transfer/deletion, and an operator-managed exact list of supported suffixes. DNSSEC signing, AAAA, www aliases, custom/migrated records, apex transfer between accounts and domain expiry/revalidation are not implemented. Recheck delegation before every deploy; an operator must suspend/reconcile superseded domains and conflicting zones. Do not promise to preserve existing email or DNSSEC when switching NS.
- At tiny installation sizes a bounded synchronous deployment is easier to inspect than a job queue. Site locks prevent duplicate deployment to one site, but system-wide fairness, per-IP login rate limits at ingress, retention, retry after host crash, and log review require an operator. If deploy times exceed the HTTP deadline, design durable queued jobs before raising timeouts. ACME issuance follows the vhost change; the definitive test is a public verified HTTPS fetch, not a successful reload.
- Operator inputs still required: management DNS suffix and SSH hostname, distinct authoritative addresses and encrypted management paths, hosting IP, registry parent addresses, eligible lab domain, public fixture repository, storage/quota capacity, maintained Node version and backup destination. These gate live rollout, not implementation. Static-only repositories can ship a Node static server; v1 does not interpret arbitrary project/build conventions. No global edge network is claimed.
