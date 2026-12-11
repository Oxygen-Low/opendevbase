# Per-user Roundcube webmail for OpenDevBase

## Goal

An authenticated OpenDevBase user can select **Webmail** in the sidebar, create a real mailbox on a delegated domain they own, and sign into Roundcube with that mailbox to receive and send email; OpenDevBase publishes and verifies the required tenant DNS records automatically.

## Context and assumptions

- Inspected `main`, HEAD `cc2a070`; only `.gitattributes` is tracked. `.hermes/`, `ops/`, `docs/`, `server/`, `src/`, the package/config files and fixtures are existing untracked work, not a blank repo. Do not regenerate, stage `.` or clean the tree. Do not read or commit runtime secrets. If the owner has not authorized committing the scaffold, do the tests/edits without commits until they do. Scoped commit commands below are for the authorized execution run only.
- The Angular sidebar renders `PAGES` by role, and `Panel` selects top-level hash routes. `/#/webmail` is a top-level workspace page for **both** roles. The separate `/domain/<name>/<tool>` URLs, multi-expanded rows, dark theme, and existing admin functions must keep working. No duplicate manual sidebar markup, new router, iframe, or plugin marketplace.
- Today, `server/panel.js` allowlists operations/fields and passes a host-only session cookie to the fixed sudo broker on stdin. `ops/broker.py` derives the actor using `principal`; `ops/core.py:owned(db, actor, sid)` checks BOTH site ID and owner. `sites.live=1` means DNS was activated, not necessarily that it is still delegated. Recheck the parent referral (and DS absence) **before each mailbox creation**. Being a panel admin/root does not override ownership for this operation. Root remains a trusted Ubuntu operator outside the tenant application boundary.
- `ops/dnsops.py:provision` presently accepts exactly A/NS/SOA, verifies A/NS/SOA at two PowerDNS servers, and rejects unknown records. It cannot simply be called unchanged on a mail-enabled zone. A new mailbox must not hijack an existing provider’s MX, SPF, DMARC or DKIM, add mail to every customer on upgrade, or undo a working web deployment.
- Mapping: “emails” = independently authenticated **virtual mailboxes**, not aliases, Linux accounts, a compose form, a shared inbox, or forwarded mail. One maintained Roundcube instance, separate Roundcube session per mailbox; full lowercase address + mailbox password, NOT SSH credentials or a master IMAP login. No auto-login/SSO. Owners can list their own addresses and create another. Password reset, delete, catch-all, delegation to other panel users, inbound migration, DNSSEC, multiple outbound IPs and IPv6 are separate work.
- Target Ubuntu 24.04 dedicated origin; software contract is Postfix 3.x + SQLite maps, Dovecot **2.3** + SQL/LMTP, Rspamd 3.x, PHP 8.3/FPM and Ubuntu-maintained Roundcube 1.6-compatible packaging. Hard-stop on incompatible daemon or app configuration versions. No mail executables on planning shell PATH; Ubuntu WSL was **stopped**, not started during planning. No tests, builds, package installations, DNS, account or external actions in this turn. Last frontend run in prior session had 23 passing tests; that is not a fresh baseline.

## Architecture

Keep management in the existing Angular → Fastify → broker path; use a root-owned provisioning intent and separate SQLite projections for Postfix routing and Dovecot authentication, never giving a mail daemon the panel session database. Use one provider MX hostname (`mx.<suffix>`) and one separate HTTPS webmail origin (`webmail.<suffix>`); Roundcube is an IMAP/SMTP client, Dovecot owns private Maildirs, and Postfix receives/submits mail with Rspamd signing authenticated outbound messages. Publish per-domain MX, SPF, selector-specific DKIM and DMARC on first mailbox creation, using the existing per-zone lock, preflight on both authorities, idempotent patches, and authoritative readback before enabling authentication.

**Order and failure contract:** authorize → validate → lock → recheck → journal public DNS intent → preflight both zones → stage one inbound recipient (no password yet) → publish/verify DNS → reauthorize → activate password + listing atomically. A pending address may **receive**, but cannot log in or send; its owner retries the same address and supplies a password again. A local `postmap` recipient lookup and Dovecot userdb home lookup must succeed after staging, before any MX write. No plaintext retained for retry. Existing ready addresses are never silently reset. UI reports `pending` versus `ready`, not “created” on a partial result. Different owners cannot list, finish, or authenticate as one another’s mailboxes.

**Inventory:** `mx.<suffix>` and `webmail.<suffix>` A → origin public IPv4, provider-managed PTR → `mx.<suffix>` with matching forward A, working outbound/inbound TCP 25 and trusted renewable TLS cert/key for the MX SAN. Webmail uses Caddy HTTPS. These are **operator infrastructure** records/certs, not tenant records. Tenant MX points to the operator host, not `mail.<customer>`; no redundant per-tenant A, wildcard, or CNAME is necessary. Start DMARC at `p=none`; publish a strict SPF for this single sender only. Do not enable on a domain with other senders without a migration design.

## Execution rules / file map

Use a disposable Ubuntu VM and test domains for operating-system and service checks. Run each RED command, see the stated failure, then apply just its GREEN block, verify, refactor only while green, and commit. Each code/config edit below is a roughly 2–5 minute copy/apply/check slice; package download, certificate issuance, DNS propagation, backup/restore and human inbox delivery take additional elapsed time. Split provisioning gates by numbered paragraph; never combine a host rollout with a feature commit. In diff fences `a/` and `b/` denote the actual repo path; new-file and append fences contain literal file content. Do not paste shell examples into a privileged production session.

- `ops/mailstore.py`, `ops/mailkeys.py`, `ops/maildns.py`, `ops/mailops.py`: validation, isolated storage, signing keys, convergence and ownership orchestration. `ops/core.py` stores only non-secret domain intent, `ops/broker.py` dispatches and emits sanitized results, `ops/dnsops.py` adds PATCH support only.
- `ops/mail/`: Ubuntu packaging/configuration, `docs/webmail.md`: installation and rollback. `server/panel.js`: strict transport allowlist. `src/app/webmail.ts`, `src/app/webmail.html`, `src/app/workspace-pages.ts`, `src/app/panel.{ts,html}`, `src/preview/backend.ts`: dark owner page, Roundcube launcher and offline preview. Tests are named in each slice.

### 0. Record baseline and get the lab inputs (read-only preflight at execution)

Run each independently: `git status --short --branch`, `git ls-files`, `git log -1 --oneline`, `npm test -- --watch=false`, `npm run test:panel`, `npm run build`, `npm run ng -- build --configuration preview`; Ubuntu: `PYTHONPATH=ops python3 -m unittest discover -s ops -p 'test_*.py' -v`, `bash ops/test-package.sh`, `node --test ops/integration/panel_flow.test.mjs`. Expect success or record names/counts of existing failures and stop on unexplained failures. Never stage `node_modules`, build artifacts, key files or database contents. Set up two panel users, one live test domain each plus one pending domain. Reserve a disposable external recipient under your control and obtain an approved independent SMTP source. Never use someone else’s mailbox or test public relaying on an unrelated server.

### 1. Constrain mailbox input and choose a Dovecot-compatible password hash

**RED.** Create `ops/test_mail_address.py`:

```python
import unittest
from mailstore import address, secret_hash
from argon2 import PasswordHasher

class Input(unittest.TestCase):
    def test_address_is_derived_not_submitted_as_a_domain(self):
        self.assertEqual(address('Ada.Notes','example.test'),'ada.notes@example.test')
        for v in ('alice@other.test','../x','a..b','.admin','x/notes','a\nb','*',''):
            with self.assertRaises(ValueError): address(v,'example.test')
    def test_dovecot_hash_not_plaintext(self):
        pw='test-only-long-passphrase!'
        h=secret_hash(pw)
        self.assertTrue(h.startswith('{ARGON2ID}$argon2id$'))
        self.assertTrue(PasswordHasher().verify(h.removeprefix('{ARGON2ID}'),pw))
        with self.assertRaises(ValueError): secret_hash('short')
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_mail_address -v`; expect missing module/function, not missing `argon2` (install test dependency `python3-argon2` first).

**GREEN.** Create `ops/mailstore.py`:

```python
import re
import sqlite3
from pathlib import Path

ROOT = Path('/var/lib/odb-mail')

def address(local, domain):
    if not isinstance(local,str) or not local.isascii(): raise ValueError('invalid mailbox name')
    local=local.lower()
    if len(local)>64 or len(local)+len(domain)+1>254 or not re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*',local):
        raise ValueError('invalid mailbox name')
    return local+'@'+domain


def secret_hash(password):
    from argon2 import PasswordHasher
    from argon2.low_level import Type
    if not isinstance(password,str) or not re.fullmatch(r'[!-~]{16,128}',password):
        raise ValueError('use 16 to 128 visible ASCII characters')
    return '{ARGON2ID}'+PasswordHasher(time_cost=3,memory_cost=65536,parallelism=1,type=Type.ID).hash(password)
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_address -v` → `OK`.

```bash
git add -- ops/mailstore.py ops/test_mail_address.py && git commit -m "feat(mail): validate virtual addresses and hash mailbox passwords"
```

### 2. Stage recipients without allowing IMAP or SMTP authentication

**RED.** Create `ops/test_mail_catalog.py`:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3, unittest
from mailstore import catalog, stage, finish, listing

class Catalog(unittest.TestCase):
    def test_retry_never_overwrites_an_active_login(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for d in ('routes','auth'):
                (root/d).mkdir(); sqlite3.connect(root/d/'db.sqlite').close()
            with catalog(root,init=True) as db:
                stage(db,'sid','a.test','me@a.test'); stage(db,'sid','a.test','me@a.test')
                self.assertEqual(listing(db,'sid'),[{'address':'me@a.test','state':'pending'}])
                self.assertIsNone(db.execute('SELECT password FROM auth.creds').fetchone()[0])
                finish(db,'sid','me@a.test','fixture-hash')
                with self.assertRaises(ValueError): stage(db,'sid','a.test','me@a.test')
                self.assertEqual(listing(db,'different'),[])
                self.assertEqual(db.execute('SELECT password FROM auth.creds').fetchone()[0],'fixture-hash')
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_mail_catalog -v`; expect missing `catalog`.

**GREEN.** Append to `ops/mailstore.py`:

```python
from contextlib import contextmanager

@contextmanager
def catalog(root=ROOT,init=False):
    routes=root/'routes/db.sqlite'; auth=root/'auth/db.sqlite'
    if not routes.is_file() or not auth.is_file(): raise RuntimeError('mail installation incomplete')
    db=sqlite3.connect(routes.as_uri()+'?mode=rw',uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    try:
        db.execute('ATTACH DATABASE ? AS auth',(auth.as_uri()+'?mode=rw',))
        if init:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS boxes(address TEXT PRIMARY KEY,site_id TEXT NOT NULL,domain TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('pending','ready')));
              CREATE INDEX IF NOT EXISTS by_site ON boxes(site_id);
              CREATE INDEX IF NOT EXISTS by_domain ON boxes(domain);
              CREATE TABLE IF NOT EXISTS auth.creds(address TEXT PRIMARY KEY,password TEXT);
            """)
        for schema in ('main','auth'):
            if db.execute('PRAGMA '+schema+'.journal_mode').fetchone()[0]!='delete': raise RuntimeError('mail requires rollback journals')
        yield db
    finally: db.close()


def listing(db,sid):
    return [dict(r) for r in db.execute('SELECT address,state FROM boxes WHERE site_id=? ORDER BY address',(sid,))]


def stage(db,sid,domain,addr):
    with db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT site_id,state FROM boxes WHERE address=?',(addr,)).fetchone()
        if row:
            if row['site_id']!=sid or row['state']!='pending': raise ValueError('mailbox already exists')
            return
        if db.execute('SELECT count(*) FROM boxes WHERE site_id=?',(sid,)).fetchone()[0]>=25: raise ValueError('mailbox limit reached')
        db.execute('INSERT INTO boxes VALUES(?,?,?,?)',(addr,sid,domain,'pending'))
        db.execute('INSERT INTO auth.creds VALUES(?,NULL)',(addr,))


def finish(db,sid,addr,digest):
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("UPDATE boxes SET state='ready' WHERE site_id=? AND address=? AND state='pending'",(sid,addr)).rowcount!=1: raise ValueError('mailbox already exists')
        if db.execute('UPDATE auth.creds SET password=? WHERE address=? AND password IS NULL',(digest,addr)).rowcount!=1: raise RuntimeError('mail catalog mismatch')
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_catalog -v` → `OK`.

```bash
git add -- ops/mailstore.py ops/test_mail_catalog.py && git commit -m "feat(mail): separate recipient routing from private credentials"
```

### 3. Keep DKIM private keys out of APIs, DNS, tenant folders and the panel DB

**RED.** Create `ops/test_mail_keys.py`:

```python
import base64, tempfile, unittest
from pathlib import Path
from cryptography.hazmat.primitives.serialization import load_der_public_key
from mailkeys import public_key

class Keys(unittest.TestCase):
    def test_stable_rsa_key_and_no_silent_regeneration(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'a.test.odb1.key'; pub=public_key(path,True)
            self.assertEqual(load_der_public_key(base64.b64decode(pub)).key_size,2048)
            self.assertEqual(public_key(path,False),pub)
            self.assertEqual(path.stat().st_mode & 0o777,0o640)
            path.unlink()
            with self.assertRaises(FileNotFoundError): public_key(path,False)
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_mail_keys -v`; expect missing `mailkeys` (install `python3-cryptography` in the lab first).

**GREEN.** Create `ops/mailkeys.py`:

```python
import base64
import os
import tempfile
from pathlib import Path
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import rsa


def public_key(path, allow_create):
    # Parent directory and filenames are broker-controlled; no tenant writes. Caller holds the zone lock.
    if allow_create and not path.exists():
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        fd,tmp=tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd,'wb') as out:
                out.write(key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.TraditionalOpenSSL,ser.NoEncryption()))
                out.flush(); os.fchown(out.fileno(),-1,path.parent.stat().st_gid); os.fchmod(out.fileno(),0o640); os.fsync(out.fileno())
            os.link(tmp,path)   # never replace a live signing key
            dfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try: os.fsync(dfd)
            finally: os.close(dfd)
        finally: Path(tmp).unlink(missing_ok=True)
    key=ser.load_pem_private_key(path.read_bytes(),password=None)
    if not isinstance(key,rsa.RSAPrivateKey) or key.key_size!=2048: raise RuntimeError('unexpected signing key')
    return base64.b64encode(key.public_key().public_bytes(ser.Encoding.DER,ser.PublicFormat.SubjectPublicKeyInfo)).decode('ascii')
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_keys -v` → `OK`.

```bash
git add -- ops/mailkeys.py ops/test_mail_keys.py && git commit -m "feat(dkim): persist one non-exportable-to-tenants signing key per domain"
```

### 4. Extend the zone deterministically; preserve web A/NS and bump SOA exactly once

**RED.** Create `ops/test_mail_records.py`:

```python
import unittest
from maildns import records,signature
from dnsops import _rrsets
from core import servers

class Records(unittest.TestCase):
    def test_generate_required_records_without_lowercasing_dkim(self):
        s={'id':'abc','name':'shop.test'}; c={'suffix':'edge.test','origin':'192.0.2.20'}
        p={'mx':'mx.edge.test','ip':'192.0.2.20','pub':'AbCd'*98}
        old=_rrsets('shop.test.',servers(s,c['suffix']),c['suffix'],c['origin'])
        new=records(s,old,p)
        self.assertEqual([r['type'] for r in new],['SOA','A','NS','MX','TXT','TXT','TXT'])
        self.assertIn('10 mx.edge.test.',str(new)); self.assertIn('v=spf1 ip4:192.0.2.20 -all',str(new))
        self.assertIn('_dmarc.shop.test.',str(new)); self.assertIn('odb1._domainkey.shop.test.',str(new))
        self.assertNotEqual(signature(new),signature(records(s,old,{**p,'pub':p['pub'].swapcase()})))
        self.assertIn(' 1 ',old[0]['records'][0]['content'])
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_mail_records -v`; expect missing `maildns`.

**GREEN.** Create `ops/maildns.py`:

```python
import copy
import ipaddress
import urllib.error
import dns.rdata
import dns.rdatatype
import dns.rdataclass
from core import servers
from dnsops import _rrsets, _query, _good, api, referral


def records(site,base,p):
    zone=site['name']+'.'; result=copy.deepcopy(base)
    soa=next(r for r in result if r['type']=='SOA')['records'][0]
    fields=soa['content'].split(); fields[2]=str(int(fields[2])+1); soa['content']=' '.join(fields)
    def rr(name,kind,value):
        result.append({'name':name,'type':kind,'ttl':300,'records':[{'content':value,'disabled':False}]})
    def txt(s): return ' '.join('"'+s[i:i+200]+'"' for i in range(0,len(s),200))
    rr(zone,'MX','10 '+p['mx']+'.')
    rr(zone,'TXT',txt('v=spf1 ip4:'+str(ipaddress.IPv4Address(p['ip']))+' -all'))
    rr('odb1._domainkey.'+zone,'TXT',txt('v=DKIM1; k=rsa; p='+p['pub']))
    rr('_dmarc.'+zone,'TXT',txt('v=DMARC1; p=none'))
    return result


def canonical(kind,rd):
    return b''.join(rd.strings) if kind=='TXT' else rd.to_digestable()


def signature(rrsets):
    return sorted((r['name'].lower(),r['type'],r['ttl'],sorted((v['disabled'],canonical(r['type'],dns.rdata.from_text('IN',r['type'],v['content']))) for v in r['records'])) for r in rrsets)
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_records -v` → `OK`.

```bash
git add -- ops/maildns.py ops/test_mail_records.py && git commit -m "feat(dns): derive MX SPF DKIM and DMARC from trusted inventory"
```

### 5. Add the PowerDNS RRset patch verb without redirecting API credentials

**RED.** Create `ops/test_mail_patch.py`:

```python
import unittest
from unittest.mock import MagicMock,patch
from dnsops import api

class Patch(unittest.TestCase):
    def test_patch_accepts_http_204(self):
        opener=MagicMock(); opener.open.return_value.__enter__.return_value.read.return_value=b''
        with patch('urllib.request.build_opener',return_value=opener):
            self.assertIsNone(api(('http://127.0.0.1:8081','fixture'),'/shop.test.',{'rrsets':[]},method='PATCH'))
        self.assertEqual(opener.open.call_args.args[0].get_method(),'PATCH')
```
Run `PYTHONPATH=ops python3 -m unittest ops.test_mail_patch`; expect unexpected keyword `method`.

**GREEN.** Edit `ops/dnsops.py` (apply this diff):

```diff
--- a/ops/dnsops.py
+++ b/ops/dnsops.py
@@ -74,5 +74,5 @@
 
 
-def api(endpoint, path, payload=None):
+def api(endpoint, path, payload=None, *, method=None):
     _endpoint(endpoint)
     url, key = endpoint
```
Edit `ops/dnsops.py` (apply this diff):

```diff
--- a/ops/dnsops.py
+++ b/ops/dnsops.py
@@ -79,5 +79,5 @@
     req = urllib.request.Request(url.rstrip('/') + '/api/v1/servers/localhost/zones' + path,
                                  data=None if payload is None else json.dumps(payload).encode(),
-                                 headers={'Content-Type': 'application/json'})
+                                 headers={'Content-Type': 'application/json'}, method=method)
     req.add_unredirected_header('X-API-Key', key)
     opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_patch ops.test_dnsops` → `OK`, including existing redirect and create-only tests.

```bash
git add -- ops/dnsops.py ops/test_mail_patch.py && git commit -m "feat(pdns): support explicit non-redirecting RRset patches"
```

### 6. Converge only from the exact base zone or exact managed mail zone

**RED.** Create `ops/test_mail_converge.py`:

```python
import copy, unittest
from unittest.mock import patch
from core import servers
from dnsops import _rrsets
from maildns import reconcile,records

class Converge(unittest.TestCase):
    def test_conflict_on_second_means_no_stage_or_write_and_retry_repairs_only_base(self):
        s={'id':'abc','name':'shop.test'}; c={'suffix':'edge.test','origin':'192.0.2.20','dns':['a','b'],'ns_ipv4':[]}
        p={'mx':'mx.edge.test','ip':c['origin'],'pub':'AbCd'}
        base=_rrsets('shop.test.',servers(s,c['suffix']),c['suffix'],c['origin']); final=records(s,base,p)
        zones={k:{'name':'shop.test.','kind':'Native','rrsets':copy.deepcopy(base)} for k in c['dns']}
        zones['b']['rrsets'][1]['records'][0]['content']='192.0.2.99'; events=[]
        def api(ep,path,payload=None,*,method=None):
            if method=='PATCH':
                self.assertEqual({r['type'] for r in payload['rrsets']},{'SOA','MX','TXT'})
                self.assertTrue(all(r['changetype']=='REPLACE' for r in payload['rrsets']))
                events.append(ep); zones[ep]['rrsets']=copy.deepcopy(final); return None
            return zones[ep]
        with patch('maildns.api',side_effect=api),patch('maildns.referral'),patch('maildns.wire_check') as wire:
            with self.assertRaisesRegex(ValueError,'DNS conflict'): reconcile(s,c,p,lambda:events.append('stage'))
            self.assertEqual(events,[])
            zones['b']['rrsets']=copy.deepcopy(final)
            reconcile(s,c,p,lambda:events.append('stage')); reconcile(s,c,p)
            self.assertEqual(events,['stage','a']); self.assertEqual(wire.call_count,2)
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_mail_converge -v`; expect missing `reconcile`.

**GREEN.** Append to `ops/maildns.py`:

```python
def wire_check(cfg,desired):
    import dns.flags
    import dns.query
    for host in cfg['ns_ipv4']:
        for send in (dns.query.tcp,dns.query.udp):
            for rr in desired:
                kind=rr['type']; q=_query(rr['name'],kind); q.use_edns(edns=0,payload=1232)
                r=send(q,host,timeout=4)
                want=sorted(canonical(kind,dns.rdata.from_text('IN',kind,v['content'])) for v in rr['records'])
                answer=[rs for rs in r.answer if rs.name==q.question[0].name and rs.rdtype==q.question[0].rdtype and rs.rdclass==dns.rdataclass.IN]
                got=sorted(canonical(kind,v) for rs in answer for v in rs)
                if not _good(q,r) or not r.flags & dns.flags.AA or len(r.answer)!=1 or got!=want: raise ValueError('mail DNS publication pending')


def reconcile(site,cfg,profile,before_write=None):
    referral(site,cfg)
    fq=site['name']+'.'; base=_rrsets(fq,servers(site,cfg['suffix']),cfg['suffix'],cfg['origin'])
    desired=records(site,base,profile); before,after=signature(base),signature(desired)
    def state(ep):
        z=api(ep,'/'+fq)    # a live mail domain must already have a verified base zone on each endpoint
        if z['name'].lower()!=fq or z['kind']!='Native' or z.get('dnssec'): raise ValueError('mail DNS conflict')
        current=signature(z['rrsets'])
        if current not in (before,after): raise ValueError('mail DNS conflict')
        return current
    todo=[ep for ep in cfg['dns'] if state(ep)==before]  # read BOTH before first mutation
    if before_write: before_write()
    changes=[{**rr,'changetype':'REPLACE'} for rr in desired if rr['type'] not in ('A','NS')]
    for ep in todo: api(ep,'/'+fq,{'rrsets':changes},method='PATCH')
    for ep in cfg['dns']:
        if state(ep)!=after: raise ValueError('mail DNS publication pending')
    wire_check(cfg,desired)
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_converge -v` → `OK`.

```bash
git add -- ops/maildns.py ops/test_mail_converge.py && git commit -m "feat(dns): preflight both authorities and resume partial mail publication"
```

### 7. Record only public DNS intent; list only the current owner’s mailboxes

**RED.** Create `ops/test_mail_owner.py`:

```python
import unittest
from core import connect,reserve
from mailops import account_page

class Owner(unittest.TestCase):
    def test_admin_is_not_an_ownership_bypass(self):
        db=connect(':memory:'); self.addCleanup(db.close)
        s=reserve(db,'odb-a','shop.test',['test'],'edge.test')
        self.assertEqual(account_page(db,{},'odb-a',s['id']),{'enabled':False,'url':None,'boxes':[]})
        for wrong in ('root','odb-b'):
            with self.assertRaises(PermissionError): account_page(db,{},wrong,s['id'])
        self.assertEqual(db.execute('SELECT count(*) FROM mail_intents').fetchone()[0],0)
```
`PYTHONPATH=ops python3 -m unittest ops.test_mail_owner` → missing `mailops`.

**GREEN.** Edit `ops/core.py` (apply this diff):

```diff
--- a/ops/core.py
+++ b/ops/core.py
@@ -25,4 +25,5 @@
         );
         CREATE UNIQUE INDEX IF NOT EXISTS one_live ON sites(name) WHERE live=1;
+        CREATE TABLE IF NOT EXISTS mail_intents(site_id TEXT PRIMARY KEY, mx TEXT NOT NULL, ip TEXT NOT NULL, pub TEXT NOT NULL);
     """)
     return db
```
Create `ops/mailops.py`:

```python
import fcntl
import ipaddress
import re
import time
from contextlib import contextmanager
from pathlib import Path
from core import owned,principal
from mailstore import ROOT,address,secret_hash,catalog,stage,finish,listing


def enabled(cfg): return cfg.get('mail_enabled') is True


def hostnames(cfg):
    suffix=cfg['suffix']; label=r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    if len(suffix)>244 or not re.fullmatch(label+r'(?:\.'+label+r')+',suffix): raise ValueError('invalid mail inventory')
    return 'mx.'+suffix,'https://webmail.'+suffix+'/'


def profile(db,site,cfg,keys):
    from mailkeys import public_key
    row=db.execute('SELECT mx,ip,pub FROM mail_intents WHERE site_id=?',(site['id'],)).fetchone()
    mx,_=hostnames(cfg); wanted={'mx':mx,'ip':str(ipaddress.IPv4Address(cfg['origin'])),
        'pub':public_key(keys/(site['name']+'.odb1.key'),row is None)}
    if row:
        if dict(row)!=wanted: raise RuntimeError('mail inventory changed; operator review required')
    else:
        with db: db.execute('INSERT INTO mail_intents VALUES(?,?,?,?)',(site['id'],wanted['mx'],wanted['ip'],wanted['pub']))
    return wanted


@contextmanager
def zone_lock(state,site):
    with (state/('zone-'+site['name']+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB); yield


def account_page(db,cfg,actor,sid,root=ROOT):
    site=owned(db,actor,sid)
    if not enabled(cfg): return {'enabled':False,'url':None,'boxes':[]}
    _,url=hostnames(cfg)
    with catalog(root) as mail: return {'enabled':True,'url':url,'boxes':listing(mail,site['id'])}
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_owner` → `OK`; disabled feature does not open a mail DB.

```bash
git add -- ops/core.py ops/mailops.py ops/test_mail_owner.py && git commit -m "feat(mail): scope mailbox reads and signing intent to an owned site"
```

### 8. Create, fail safely and retry without exposing a password

**RED.** Create `ops/test_mail_create.py`:

```python
import sqlite3,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from core import connect,issue,reserve
from mailstore import catalog
from mailops import create_box,account_page

class Create(unittest.TestCase):
    def test_failure_keeps_pending_retryable_and_never_changes_ready_password(self):
        db=connect(':memory:'); self.addCleanup(db.close); root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for d in ('routes','auth','keys'): (root/d).mkdir()
        for d in ('routes','auth'): sqlite3.connect(root/d/'db.sqlite').close()
        with catalog(root,init=True): pass
        for u in ('odb-a','odb-b'): db.execute("INSERT INTO users VALUES(?,'user')",(u,))
        tok=issue(db,'odb-a','session',int(time.time())); bad=issue(db,'odb-b','session',int(time.time()))
        cfg={'mail_enabled':True,'suffix':'edge.test','origin':'192.0.2.20'}
        s=reserve(db,'odb-a','shop.test',['test'],cfg['suffix']); pw='local-fixture-passphrase!'
        def create(token): return create_box(db,cfg,root,token,s['id'],'help',pw,root)
        def failed(site,c,p,stage): stage(); raise ValueError('mail DNS publication pending')
        with patch('dnsops.referral'),patch('mailops.recipient_ready'),patch('maildns.reconcile',side_effect=failed) as dns:
            with self.assertRaises(PermissionError): create(bad)
            with self.assertRaisesRegex(ValueError,'activate DNS'): create(tok)
            dns.assert_not_called(); self.assertEqual(list((root/'keys').iterdir()),[])
            with db: db.execute('UPDATE sites SET live=1 WHERE id=?',(s['id'],))
            with self.assertRaisesRegex(ValueError,'publication pending'): create(tok)
            self.assertEqual(account_page(db,cfg,'odb-a',s['id'],root)['boxes'][0]['state'],'pending')
            dns.side_effect=lambda s,c,p,stage: stage()
            create(tok)
            with self.assertRaisesRegex(ValueError,'already exists'): create(tok)
            self.assertEqual(account_page(db,cfg,'odb-a',s['id'],root)['boxes'],[{'address':'help@shop.test','state':'ready'}])
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_mail_create -v`; expect missing `create_box`.

**GREEN.** Append to `ops/mailops.py`:

```python
def recipient_ready(addr):
    import subprocess
    def checked(*cmd):
        return subprocess.check_output(cmd,timeout=8,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,text=True).strip()
    for unit in ('postfix','dovecot','rspamd'):
        if checked('/usr/bin/systemctl','is-active',unit)!='active': raise RuntimeError('mail services unavailable')
    if checked('/usr/sbin/postmap','-q',addr,'sqlite:/etc/postfix/odb-addresses.cf')!=addr: raise RuntimeError('recipient map unavailable')
    local,domain=addr.split('@')
    if checked('/usr/bin/doveadm','user','-f','home',addr)!='/var/vmail/'+domain+'/'+local: raise RuntimeError('maildir unavailable')


def create_box(db,cfg,state,token,sid,local,password,root=ROOT):
    from dnsops import referral
    from maildns import reconcile
    def authorize():
        actor=principal(db,token,int(time.time())); s=owned(db,actor,sid)
        if not enabled(cfg): raise ValueError('mail is disabled')
        if not s['live']: raise ValueError('activate DNS first')
        return s
    s=authorize(); addr=address(local,s['name'])
    with zone_lock(state,s):
        s=authorize()
        referral(s,cfg)  # stale delegation must not even generate a key or intent
        digest=secret_hash(password)
        p=profile(db,s,cfg,root/'keys')
        with catalog(root) as mail:
            def prepare():
                authorize(); stage(mail,sid,s['name'],addr); recipient_ready(addr)
            reconcile(s,cfg,p,prepare)
            # Serialize the last authorization check with role/session revocations.
            with db:
                db.execute('BEGIN IMMEDIATE'); authorize(); finish(mail,sid,addr,digest)
    return {'ok':True}
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_create -v` → `OK`.

```bash
git add -- ops/mailops.py ops/test_mail_create.py && git commit -m "feat(mailbox): stage delivery and activate credentials only after DNS readback"
```

### 9. Wire both RPCs and make normal zone reactivation mail-aware

**RED.** Create `ops/test_mail_rpc.py`:

```python
import tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from core import connect,issue,reserve
from broker import rpc,activate

class MailRpc(unittest.TestCase):
    def test_owner_is_always_session_derived(self):
        db=connect(':memory:'); self.addCleanup(db.close)
        db.execute("INSERT INTO users VALUES('odb-a','user')")
        cfg={'suffix':'edge.test'}; s=reserve(db,'odb-a','shop.test',['test'],cfg['suffix'])
        root=issue(db,'root','session',int(time.time())); user=issue(db,'odb-a','session',int(time.time()))
        req={'op':'mail-list','args':{'id':s['id']},'token':user}
        self.assertEqual(rpc(db,cfg,req)['enabled'],False)
        with self.assertRaises(PermissionError): rpc(db,cfg,{**req,'token':root})
        with self.assertRaises(ValueError): rpc(db,cfg,{**req,'args':{**req['args'],'actor':'root'}})
        with self.assertRaises(PermissionError): rpc(db,cfg,{'op':'mail-create','token':root,'args':{'id':s['id'],'local':'me','password':'not-used'}})
    def test_reactivation_with_intent_never_calls_base_only_writer(self):
        db=connect(':memory:'); self.addCleanup(db.close)
        s=reserve(db,'odb-a','shop.test',['test'],'edge.test')
        with db: db.execute('INSERT INTO mail_intents VALUES(?,?,?,?)',(s['id'],'mx.edge.test','192.0.2.20','AbCd'))
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch('broker.STATE',folder),patch('dnsops.provision') as web,patch('mailops.recheck') as mail:
            activate(db,{'mail_enabled':True},'odb-a',s['id']); web.assert_not_called(); mail.assert_called_once()
```
`PYTHONPATH=ops python3 -m unittest ops.test_mail_rpc` → unknown operation / missing mail-aware branch.

**GREEN.** Append to `ops/mailops.py`:

```python
def recheck(db,site,cfg,root=ROOT):
    from maildns import reconcile
    if not enabled(cfg): raise ValueError('mail is disabled')
    with catalog(root) as mail:
        boxes=listing(mail,site['id'])
        if not boxes: raise ValueError('retry first mailbox in Webmail')
        recipient_ready(boxes[0]['address'])
    reconcile(site,cfg,profile(db,site,cfg,root/'keys'))
```
Edit `ops/broker.py` (apply this diff):

```diff
--- a/ops/broker.py
+++ b/ops/broker.py
@@ -19,5 +19,5 @@
 STATE = Path('/var/lib/opendevbase')
 CONFIG = Path('/etc/opendevbase/config.json')
-PARAMS = {'login': ('ticket',), 'status': (), 'logout': (), 'create': ('name', 'key'),
+PARAMS = {'mail-list': ('id',), 'mail-create': ('id','local','password'), 'login': ('ticket',), 'status': (), 'logout': (), 'create': ('name', 'key'),
           'role': ('name', 'role'), 'add': ('domain',), 'activate': ('id',), 'deploy': ('id', 'repo')}
 
```
Edit `ops/broker.py` (apply this diff):

```diff
--- a/ops/broker.py
+++ b/ops/broker.py
@@ -32,5 +32,9 @@
         if taken:
             raise ValueError('zone already hosted; contact operator')
-        provision(site, cfg)
+        if db.execute('SELECT 1 FROM mail_intents WHERE site_id=?',(sid,)).fetchone():
+            from mailops import recheck
+            recheck(db,site,cfg)
+        else:
+            provision(site,cfg)
         with db:
             db.execute('UPDATE sites SET live=1 WHERE id=?', (site['id'],))
```
Edit `ops/broker.py` (apply this diff):

```diff
--- a/ops/broker.py
+++ b/ops/broker.py
@@ -82,4 +82,12 @@
         actor = principal(db, token, now)
         level = role(db, actor)
+        if op=='mail-list':
+            from mailops import account_page
+            return account_page(db,cfg,actor,args['id'])
+        if op=='mail-create':
+            from mailops import create_box
+            result=create_box(db,cfg,STATE,token,args['id'],args['local'],args['password'])
+            syslog.syslog(syslog.LOG_NOTICE,f'OpenDevBase actor={actor} op=mail-create')
+            return result
         if op == 'status':
             sites = [dict(r) for r in db.execute('SELECT * FROM sites WHERE owner=? ORDER BY name', (actor,))]
```
Edit `ops/broker.py` (apply this diff):

```diff
--- a/ops/broker.py
+++ b/ops/broker.py
@@ -123,5 +123,5 @@
 
 
-PUBLIC_ERRORS = {'host session revocation pending', 'parent DS absent or removed must be confirmed', 'unknown operation', 'invalid arguments', 'admin required', 'invalid ticket', 'sign in again',
+PUBLIC_ERRORS = {'retry first mailbox in Webmail','mail DNS conflict','mail DNS publication pending','invalid mailbox name','use 16 to 128 visible ASCII characters','mailbox already exists','mailbox limit reached','mail is disabled','host session revocation pending', 'parent DS absent or removed must be confirmed', 'unknown operation', 'invalid arguments', 'admin required', 'invalid ticket', 'sign in again',
                  'activate DNS first', 'delegation pending at parent', 'not your site', '20-site limit',
                  'choose a supported registrable domain', 'invalid managed username', 'invalid role',
```


**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_mail_rpc ops.test_broker` → `OK`; unauthorized create/list performs no network, disk or MTA work.

```bash
git add -- ops/mailops.py ops/broker.py ops/test_mail_rpc.py && git commit -m "feat(broker): authorize mailbox RPC and retain managed mail DNS on reactivation"
```

### 10. Allowlist the two transport shapes and nothing more

**RED.** Append to `server/panel.test.js`:

```js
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
```
`node --test server/panel.test.js` → expected 200, got 400.

**GREEN.** Edit `server/panel.js` (apply this diff):

```diff
--- a/server/panel.js
+++ b/server/panel.js
@@ -6,4 +6,5 @@
 const expiredCookie = `__Host-odb=${cookieFlags}; Max-Age=0`;
 const fields = {
+  'mail-list': ['id'], 'mail-create': ['id','local','password'],
   login: ['ticket'], logout: [], status: [], create: ['name', 'key'],
   role: ['name', 'role'], add: ['domain'], activate: ['id'], deploy: ['id', 'repo'],
```
Edit `server/panel.js` (apply this diff):

```diff
--- a/server/panel.js
+++ b/server/panel.js
@@ -81,4 +81,13 @@
         return { ok: true };
       }
+      if (op === 'mail-list') {
+        const {enabled,url,boxes}=result;
+        if (typeof enabled!=='boolean' || !Array.isArray(boxes) || boxes.length>25 ||
+            (enabled ? typeof url!=='string' || !/^https:\/\/webmail\.[a-z0-9.-]+\/$/.test(url) : url!==null)) throw new Error('invalid mail inventory');
+        return {enabled,url,boxes:boxes.map(({address,state})=>{
+          if (typeof address!=='string' || !['ready','pending'].includes(state)) throw new Error('invalid mailbox');
+          return {address,state};
+        })};
+      }
       if (op === 'status') {
         const { actor, role, users, sites } = result;
```


**Verify:** `node --test server/panel.test.js` → 10 pass given the inspected 9-test baseline. Existing 8 KiB body cap, same-origin header, secure cookie, `no-store`, disabled logger and fixed sudo argv remain unchanged.

```bash
git add -- server/panel.js server/panel.test.js && git commit -m "feat(api): expose mailbox creation and a sanitized owner listing"
```

### 11. Implement the dark per-domain mailbox page and explicit Roundcube login link

**RED.** Create `src/app/webmail.spec.ts`:

```typescript
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Webmail } from './webmail';

it('posts only the selected live site id and clears the mailbox password before readback', () => {
  TestBed.configureTestingModule({imports:[Webmail],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(Webmail); const h=TestBed.inject(HttpTestingController);
  const s={id:'s1',name:'mine.test',live:1,ns:[],release:null};
  f.componentRef.setInput('sites',[s,{...s,id:'s2',name:'waiting.test',live:0}]); f.detectChanges();
  const listed={enabled:true,url:'https://webmail.edge.test/',boxes:[]};
  const list=h.expectOne('/api/panel'); expect(list.request.body).toEqual({op:'mail-list',args:{id:'s1'}}); list.flush(listed); f.detectChanges();
  const el:HTMLElement=f.nativeElement; expect(el.querySelectorAll('option').length).toBe(1);
  const local=el.querySelector<HTMLInputElement>('[name=local]')!, pw=el.querySelector<HTMLInputElement>('[name=mailpass]')!;
  local.value='help'; pw.value='test-fixture-secret!'; el.querySelector('form')!.dispatchEvent(new Event('submit',{cancelable:true}));
  const create=h.expectOne('/api/panel'); expect(create.request.body).toEqual({op:'mail-create',args:{id:'s1',local:'help',password:'test-fixture-secret!'}});
  expect(pw.value).toBe(''); expect(create.request.headers.get('X-ODB-Panel')).toBe('1'); create.flush({ok:true});
  h.expectOne('/api/panel').flush({...listed,boxes:[{address:'help@mine.test',state:'ready'}]}); f.detectChanges();
  expect(el.textContent).toContain('help@mine.test'); expect(el.querySelector('a')?.href).toBe(listed.url); h.verify();
});
```
`npm test -- --watch=false --include=src/app/webmail.spec.ts` → cannot resolve `./webmail`.

**GREEN.** Create `src/app/webmail.ts`:

```typescript
import { Component, DestroyRef, EventEmitter, Input, OnChanges, Output, inject, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import type { Site } from './panel';
import { PREVIEW_MODE } from './preview-mode';

interface MailList { enabled:boolean; url:string|null; boxes:{address:string;state:'ready'|'pending'}[] }
@Component({selector:'odb-webmail',templateUrl:'./webmail.html',styles:`label{display:grid;gap:.35rem;margin:.8rem 0}select{color:var(--text);background:var(--input);border:1px solid var(--line);padding:.6rem;border-radius:.4rem}ul{padding-left:1.2rem}li{overflow-wrap:anywhere}form{max-width:35rem}`})
export class Webmail implements OnChanges {
  @Input({required:true}) sites:Site[]=[];
  @Output() expired=new EventEmitter<HttpErrorResponse>();
  readonly preview=inject(PREVIEW_MODE); private http=inject(HttpClient); private destroy=inject(DestroyRef);
  readonly id=signal(''); readonly data=signal<MailList|null>(null); readonly busy=signal(false); readonly message=signal('');
  private revision=0;
  get live(){ return this.sites.filter(s=>s.live); }
  get domain(){ return this.live.find(s=>s.id===this.id())?.name; }
  ngOnChanges(){
    const id=this.live.some(s=>s.id===this.id())?this.id():this.live[0]?.id??'';
    if(id!==this.id() || (id && !this.busy() && !this.data()))this.select(id);
  }
  private post<T>(op:string,args:Record<string,string>){
    return this.http.post<T>('/api/panel',{op,args},{headers:{'X-ODB-Panel':'1'}}).pipe(takeUntilDestroyed(this.destroy));
  }
  private failed(e:HttpErrorResponse,rev:number){
    if(rev!==this.revision)return; this.busy.set(false);
    if(e.status===401 || (e.status===403 && e.error?.error==='sign in again')){this.data.set(null); this.expired.emit(e);return;}
    this.message.set((typeof e.error?.error==='string'?e.error.error:'Mail service unavailable')+'. Refresh the mailbox list before retrying.');
  }
  select(id:string,notice=''){
    const rev=++this.revision; this.id.set(id); this.data.set(null); this.message.set(notice); this.busy.set(!!id);
    if(!id)return;
    this.post<MailList>('mail-list',{id}).subscribe({next:r=>{if(rev===this.revision){this.data.set(r);this.busy.set(false);}},error:e=>this.failed(e,rev)});
  }
  create(local:string,pw:HTMLInputElement){
    if(this.busy()||!this.data()?.enabled||!this.domain)return;
    const id=this.id(),rev=++this.revision; const password=this.preview?'':pw.value; pw.value=''; this.busy.set(true);this.message.set('Preparing mailbox and verifying DNS…');
    this.post<{ok:boolean}>('mail-create',{id,local,password}).subscribe({next:()=>{if(rev===this.revision)this.select(id,'Mailbox provisioning completed.');},error:e=>this.failed(e,rev)});
  }
}
```
Create `src/app/webmail.html`:

```html
<section class="card"><h2>Mailboxes</h2>
@if(live.length){
  <label>Domain <select #domainSelect [value]="id()" [disabled]="busy()" (change)="select(domainSelect.value)">
    @for(s of live;track s.id){<option [value]="s.id" [selected]="s.id===id()">{{s.name}}</option>}
  </select></label>
  <button type="button" [disabled]="busy()" (click)="select(id())">Refresh mailbox list</button>
  <p role="status">{{message() || (busy()?'Loading…':'')}}</p>
  @if(data();as m){
    @if(!m.enabled){<p>Mail is not configured on this server. Contact your operator.</p>}
    @else {
      @if(preview){<p>Preview only. No inbox, DNS server or mail service is connected.</p>}
      @else if(m.url){<p><a [href]="m.url" target="_blank" rel="noopener noreferrer">Open Roundcube webmail</a></p><p>Sign in with your full email address and mailbox password, not a panel ticket.</p>}
      <ul>@for(b of m.boxes;track b.address){<li>{{b.address}} · {{b.state}}</li>}@empty{<li>No mailboxes on this domain.</li>}</ul>
      <h3>Create mailbox</h3><form (submit)="$event.preventDefault();create(local.value,pass)">
        <label>Address before &#64;{{domain()}} <input #local name="local" required maxlength="64" autocomplete="off" spellcheck="false"></label>
        <label>New mailbox password <input #pass type="password" name="mailpass" autocomplete="new-password" [disabled]="preview" [required]="!preview" minlength="16" maxlength="128"></label>
        <p>{{preview?'Do not enter credentials in preview.':'Use 16–128 visible ASCII characters, without spaces. Save this password; it is not shown again.'}}</p>
        <p>The first mailbox publishes mail DNS for this domain. Do not continue if you still use another mail provider. To finish a pending address, enter the same local part and choose a password again.</p>
        <button class="primary" [disabled]="busy()">Create mailbox</button>
      </form>
    }
  }
} @else {<p>No verified domains in this account. Add a domain and activate its DNS before creating a mailbox.</p>}
</section>
```


**Verify:** `npm test -- --watch=false --include=src/app/webmail.spec.ts` → 1 passes; list response, not the form, supplies the displayed address.

```bash
git add -- src/app/webmail.spec.ts src/app/webmail.ts src/app/webmail.html && git commit -m "feat(ui): manage virtual mailboxes without storing credentials in the browser"
```

### 12. Mount Webmail in the existing workspace sidebar for both roles

**RED.** Edit `src/app/panel.spec.ts` (apply this diff):

```diff
--- a/src/app/panel.spec.ts
+++ b/src/app/panel.spec.ts
@@ -55,4 +55,10 @@
     expect(el.querySelector('a[href="/#/host-access"]')).toBeNull();
     expect(window.location.hash).toBe('#/overview');
+  });
+  it('gives normal tenants a Webmail sidebar page without admin privileges', () => {
+    status(tenant); openPage('webmail');
+    expect(el.querySelector('main h1')?.textContent).toBe('Webmail');
+    expect(el.textContent).toContain('No verified domains');
+    expect(el.querySelector('a[href="/#/accounts"]')).toBeNull();
   });
   function button(label: string) {
```
`npm test -- --watch=false --include=src/app/panel.spec.ts` → missing sidebar route.

**GREEN.** Edit `src/app/workspace-pages.ts` (apply this diff):

```diff
--- a/src/app/workspace-pages.ts
+++ b/src/app/workspace-pages.ts
@@ -3,4 +3,5 @@
   { id: 'domains', label: 'Domains', description: 'Expand a website to manage its DNS, files, deployments, and runtime.', admin: false, icon: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M3 12h18 M12 3c5 5 5 13 0 18-5-5-5-13 0-18z' },
   { id: 'deployments', label: 'Deployments', description: 'Publish Node sites from Git once their DNS is active.', admin: false, icon: 'M4 14v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5 M12 15V3m-5 5 5-5 5 5' },
+  { id: 'webmail', label: 'Webmail', description: 'Create mailboxes for your domains and open Roundcube.', admin: false, icon: 'M3 5h18v14H3z M3 6l9 7 9-7' },
   { id: 'accounts', label: 'Accounts', description: 'Create managed accounts and control who can administer this host.', admin: true, icon: 'M15 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0z M3 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2 M17 4a4 4 0 0 1 0 8 M21 15a4 4 0 0 1 2 4' },
   { id: 'host-access', label: 'Host access', description: 'Connect to the Ubuntu host with your administrator identity.', admin: true, icon: 'M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z M7 9l3 3-3 3m6 0h4' },
```
Edit `src/app/panel.ts` (apply this diff):

```diff
--- a/src/app/panel.ts
+++ b/src/app/panel.ts
@@ -4,4 +4,5 @@
 import { PREVIEW_MODE } from './preview-mode';
 import { Sidebar } from './sidebar';
+import { Webmail } from './webmail';
 import { AddRequest, DomainManager } from './domain-manager';
 import { DomainToolPage } from './domain-tool-page';
```
Edit `src/app/panel.ts` (apply this diff):

```diff
--- a/src/app/panel.ts
+++ b/src/app/panel.ts
@@ -19,5 +19,5 @@
 @Component({
   selector: 'odb-panel', templateUrl: './panel.html', styleUrl: './panel.css',
-  imports: [Sidebar, DomainManager, DomainToolPage, GitDeploy],
+  imports: [Sidebar, DomainManager, DomainToolPage, GitDeploy, Webmail],
   host: { '(document:visibilitychange)': 'onVisibilityChange()', '(window:hashchange)': 'syncPage(true)',
           '(window:popstate)': 'syncPage(true)', '(click)': 'onWorkspaceLink($event)' },
```
Edit `src/app/panel.ts` (apply this diff):

```diff
--- a/src/app/panel.ts
+++ b/src/app/panel.ts
@@ -121,5 +121,5 @@
   }
 
-  private failure(err: HttpErrorResponse) {
+  failure(err: HttpErrorResponse) {
     this.busy.set('');
     this.notice.set('');
```
Edit `src/app/panel.html` (apply this diff):

```diff
--- a/src/app/panel.html
+++ b/src/app/panel.html
@@ -36,4 +36,5 @@
         }
       }
+      @if (page().id === 'webmail') { <odb-webmail [sites]="s.sites" (expired)="failure($event)" /> }
       @if (page().id === 'deployments') {
       <section class="card"><h2>Git deployments</h2>
```


**Verify:** `npm test -- --watch=false --include=src/app/panel.spec.ts` → new test plus existing panel cases pass; mobile Menu inherits the link from `PAGES`.

```bash
git add -- src/app/workspace-pages.ts src/app/panel.ts src/app/panel.html src/app/panel.spec.ts && git commit -m "feat(navigation): add the authenticated Webmail page"
```

### 13. Keep preview useful without running Roundcube or collecting credentials

**RED.** Append to `src/preview/backend.spec.ts`:

```typescript
it('simulates mail only on a live own preview domain, without credentials or external links',async()=>{
  const post=mount('?view=user');const s=await post<Snapshot>('status');const id=s.sites.find(x=>x.live)!.id;
  await expect(post('mail-create',{id:'foreign',local:'help',password:''})).rejects.toMatchObject({status:403});
  await post('mail-create',{id,local:'help',password:''});
  const r=await post<{url:null;boxes:{address:string}[]}>('mail-list',{id});
  expect(r.url).toBeNull();expect(r.boxes[0].address).toBe('help@'+s.sites.find(x=>x.id===id)!.name);
});
```
`npm test -- --watch=false --include=src/preview/backend.spec.ts` → unsupported operation.

**GREEN.** Edit `src/preview/backend.ts` (apply this diff):

```diff
--- a/src/preview/backend.ts
+++ b/src/preview/backend.ts
@@ -21,4 +21,6 @@
     sites: [site(this.tenant ? 'river-journal' : 'northstar-studio', true), site('meadow-catalog', false)],
   };
+
+  private readonly boxes=new Map<string,{address:string;state:'ready'}[]>();
 
   override handle(req: HttpRequest<unknown>) {
```
Edit `src/preview/backend.ts` (apply this diff):

```diff
--- a/src/preview/backend.ts
+++ b/src/preview/backend.ts
@@ -33,4 +33,13 @@
     const ok = () => of(new HttpResponse({ body: { ok: true } }));
     if (op === 'status') return of(new HttpResponse({ body: structuredClone(this.data) }));
+    if(op==='mail-list'||op==='mail-create'){
+      const s=this.data.sites.find(v=>v.id===args['id']); if(!s)return fail('not your site',403);
+      const boxes=this.boxes.get(s.id)??[];
+      if(op==='mail-list')return of(new HttpResponse({body:{enabled:true,url:null,boxes:structuredClone(boxes)}}));
+      if(!s.live)return fail('activate DNS first'); const local=(args['local']??'').toLowerCase();
+      if(args['password']!==''||local.length>64||!/^([a-z0-9]+[._-])*[a-z0-9]+$/.test(local))return fail('use a sample local name, no password');
+      const address=local+'@'+s.name;if(boxes.length>=25||boxes.some(b=>b.address===address))return fail('mailbox exists or quota reached');
+      this.boxes.set(s.id,[...boxes,{address,state:'ready'}]);return ok();
+    }
     if (op === 'add') {
       const domain = (args['domain'] || '').toLowerCase();
```


**Verify:** `npm test -- --watch=false --include=src/preview/backend.spec.ts` → 4 pass on inspected baseline; reloading resets demo rows.

```bash
git add -- src/preview/backend.ts src/preview/backend.spec.ts && git commit -m "feat(preview): simulate owner-scoped mailboxes in memory only"
```

## Mail data plane (implementation and deployment assets, not steps to perform in plan mode)

Work in a throwaway **clean** Ubuntu 24.04 origin with its public firewall CLOSED during setup. Keep the working panel and the DNS lab from task 0. Each subtask below is one config edit + its check; do not install over an existing MTA, Dovecot deployment, PHP pool or mail store. If mail already exists, plan migration separately. Set `mail_enabled` to `false` or omit it until all host gates pass. Mail dependencies must be lazily imported on mail branches so a web-only host with no Argon2, cryptography, or MTA still boots. The hostname derivation and IPv4 **must** match `ops/mailops.py:hostnames` and the current `cfg.origin`. Do not provision real domains during implementation.

### 14a. Package preflight and directories (lab setup; no Git change)

Read `docs/ubuntu.md` and complete the existing hosting preflight first. Root shell on the authorized lab host. Set `SUFFIX` to the configured provider suffix, not a tenant-controlled string. Set `REPO` to the root-owned reviewed source checkout. Set `MX_CERT`/`MX_KEY` to paths supplied by your certificate manager and `export OPS_CONTACT` as a monitored external operator address. Complete the sudo I/O-log check in step 18.2 **before any test using a real password**. Do not print or copy a key into this repository. Use a dedicated cert renewal mechanism (provider DNS-01 or an existing cert manager) for `mx.$SUFFIX`; a certificate merely issued for `panel.$SUFFIX` does not cover it. The script **references** stable renewable files under `/etc/odb-mail/tls/`. The webmail hostname obtains its own HTTPS cert via Caddy.

```bash
set -euo pipefail
: "${SUFFIX:?trusted provider suffix}" "${REPO:?reviewed checkout}" "${MX_CERT:?renewable fullchain path}" "${MX_KEY:?renewable private key path}"
[[ "$SUFFIX" =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] && cd "$REPO"
export MX="mx.$SUFFIX" WEBMAIL="webmail.$SUFFIX"
# Use distro packages, select SQLite via dbconfig-common for Roundcube, no public Apache listener.
apt-get update
apt-get install --no-install-recommends postfix postfix-sqlite dovecot-core dovecot-imapd dovecot-lmtpd dovecot-sqlite rspamd redis-server php8.3-fpm php8.3-sqlite3 roundcube-core roundcube-sqlite3 python3-argon2 python3-cryptography swaks openssl dnsutils sqlite3
postconf -h mail_version; dovecot --version; php -v; dpkg-query -W roundcube-core rspamd
postconf -m | grep -Fx sqlite; doveadm pw -l | grep -w ARGON2ID
getent group postfix; getent group dovecot; getent group _rspamd; getent passwd www-data
# Hard gate: fresh vmail name and numeric UID/GID 5000 must ALL be free.
for k in vmail 5000; do ! getent passwd "$k" || exit 1; ! getent group "$k" || exit 1; done
groupadd -g 5000 vmail; useradd -u 5000 -g vmail -d /var/vmail -M -s /usr/sbin/nologin vmail
install -d -o vmail -g vmail -m 0700 /var/vmail
install -d -m 0755 /var/lib/odb-mail /etc/odb-mail /etc/odb-mail/tls
install -d -o root -g postfix -m 0750 /var/lib/odb-mail/routes
install -d -o root -g dovecot -m 0750 /var/lib/odb-mail/auth
install -d -o root -g _rspamd -m 0750 /var/lib/odb-mail/keys
for pair in routes:postfix auth:dovecot; do dir=${pair%:*}; grp=${pair#*:}; f=/var/lib/odb-mail/$dir/db.sqlite; test ! -e "$f"; install -o root -g "$grp" -m 0640 /dev/null "$f"; done
# No installed mail server can traverse the broker's private STATE directory.
install -m 0644 ops/{mailstore,mailops,maildns,mailkeys,core,dnsops}.py /opt/opendevbase/ops/
install -m 0755 ops/broker.py /opt/opendevbase/ops/broker.py
(cd /opt/opendevbase/ops && /usr/bin/python3 -c 'from mailstore import catalog; from contextlib import ExitStack; s=ExitStack(); s.enter_context(catalog(init=True)); s.close()')
ln -s "$MX_CERT" /etc/odb-mail/tls/fullchain.pem; ln -s "$MX_KEY" /etc/odb-mail/tls/privkey.pem
openssl x509 -in "$MX_CERT" -noout -checkhost "$MX"; openssl x509 -in "$MX_CERT" -noout -checkend 604800
openssl genpkey -genparam -algorithm DH -pkeyopt group:ffdhe2048 -out /etc/odb-mail/tls/dh.pem
```

Expected: compatible versions, `sqlite` and `ARGON2ID` present, required service principals exist, hostname match and at least 7 days remaining, usable key permissions for root daemon startup, both DBs initialized with DELETE journals. If apt starts/reconfigures services, keep firewall closed; deselect automatic web-server integration. Do not open 25/587/993 yet. Do **not** use `install /dev/null` on existing DBs. Subsequent upgrades only run schema migrations, not first-install commands. Check available space and establish a separate monitored backup/retention policy for `/var/vmail`; do not put it under tenant site directories.

### 14b. Route only known virtual recipients; require TLS and SASL for submission

**RED.** Fresh lab: `postconf -h virtual_mailbox_domains | grep -Fx proxy:sqlite:/etc/postfix/odb-domains.cf` must fail before edits. Root console required only for the following lab install.

**GREEN.** Create `ops/mail/odb-domains.cf`:

```text
dbpath = /var/lib/odb-mail/routes/db.sqlite
query = SELECT 1 FROM boxes WHERE domain = lower('%s') LIMIT 1
```
Create `ops/mail/odb-addresses.cf`:

```text
dbpath = /var/lib/odb-mail/routes/db.sqlite
query = SELECT address FROM boxes WHERE address = lower('%s')
```
Create `ops/mail/postfix.sh`:

```bash
#!/bin/bash
set -euo pipefail
: "${MX:?operator MX hostname}"
[[ "$MX" =~ ^mx\.[a-z0-9-]+(\.[a-z0-9-]+)+$ ]]
# Fresh host only. proxymap does SQLite lookups outside the smtpd chroot.
postconf -e "myhostname = $MX" 'mydestination = localhost' 'inet_protocols = ipv4' 'inet_interfaces = all'  'mynetworks = 127.0.0.0/8' 'smtpd_relay_restrictions = reject_unauth_destination'  'relay_domains =' 'virtual_alias_maps =' 'virtual_mailbox_domains = proxy:sqlite:/etc/postfix/odb-domains.cf'  'virtual_mailbox_maps = proxy:sqlite:/etc/postfix/odb-addresses.cf' 'virtual_transport = lmtp:unix:private/odb-lmtp'  'smtpd_reject_unlisted_recipient = yes' 'disable_vrfy_command = yes' 'smtpd_sasl_auth_enable = no'  'smtpd_tls_security_level = may' 'smtpd_tls_auth_only = yes' 'smtp_tls_security_level = may'  'smtpd_tls_cert_file = /etc/odb-mail/tls/fullchain.pem' 'smtpd_tls_key_file = /etc/odb-mail/tls/privkey.pem'  'smtpd_tls_mandatory_protocols = >=TLSv1.2' 'smtpd_sasl_type = dovecot' 'smtpd_sasl_path = private/odb-auth'  'smtpd_sender_login_maps = proxy:sqlite:/etc/postfix/odb-addresses.cf' 'smtpd_sasl_security_options = noanonymous'  'smtpd_milters = inet:127.0.0.1:11332' 'milter_default_action = tempfail' 'milter_protocol = 6'  'milter_mail_macros = i {mail_addr} {client_addr} {auth_authen} {auth_type} {auth_author}'  'authorized_submit_users = root' 'message_size_limit = 26214400' 'smtpd_recipient_limit = 50'
postconf -M 'submission/inet=submission inet n - n - - smtpd'
postconf -P 'submission/inet/smtpd_tls_security_level=encrypt' 'submission/inet/smtpd_sasl_auth_enable=yes'  'submission/inet/smtpd_relay_restrictions=permit_sasl_authenticated,reject'  'submission/inet/smtpd_recipient_restrictions=permit_sasl_authenticated,reject'  'submission/inet/smtpd_sender_restrictions=reject_non_fqdn_sender,reject_authenticated_sender_login_mismatch'  'submission/inet/milter_macro_daemon_name=ORIGINATING' 'submission/inet/smtpd_client_message_rate_limit=30'  'submission/inet/smtpd_client_recipient_rate_limit=100' 'submission/inet/smtpd_client_event_limit_exceptions='
# Route required infrastructure contacts, but no wildcard alias or relay.
: "${OPS_CONTACT:?an operator-controlled deliverable external address}"
[[ "$OPS_CONTACT" =~ ^[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+$ && "${OPS_CONTACT#*@}" != "$MX" ]]
printf 'postmaster@%s %s\nabuse@%s %s\n' "$MX" "$OPS_CONTACT" "$MX" "$OPS_CONTACT" > /etc/postfix/odb-operator
postmap /etc/postfix/odb-operator
postconf -e "virtual_alias_domains = $MX" 'virtual_alias_maps = hash:/etc/postfix/odb-operator'
postfix check
```

Install: `install -m 0644 ops/mail/odb-{addresses,domains}.cf /etc/postfix/ && bash ops/mail/postfix.sh`. These mappings contain no password, private key, owner ID or panel token. No `permit_mynetworks` relay bypass, including for hosted processes or localhost. Do not accept mail for arbitrary domains. Do not add a port-25 AUTH override in `master.cf`.

**Verify:** `postconf -h virtual_mailbox_domains && postconf -P submission/inet/smtpd_tls_security_level` → `proxy:sqlite:/etc/postfix/odb-domains.cf` and `submission/inet/smtpd_tls_security_level=encrypt`; run real recipient/relay gates below.

```bash
git add -- ops/mail/odb-addresses.cf ops/mail/odb-domains.cf ops/mail/postfix.sh && git commit -m "feat(smtp): route virtual recipients and constrain submission"
```

### 14c. Isolate full-address IMAP identities and Maildirs

**RED.** `test -f /etc/dovecot/odb-sql.conf.ext` → nonzero before installing on the fresh lab VM.

**GREEN.** Create `ops/mail/dovecot.conf.in`:

```text
protocols = imap lmtp
listen = *
ssl = required
ssl_min_protocol = TLSv1.2
ssl_cert = </etc/odb-mail/tls/fullchain.pem
ssl_key = </etc/odb-mail/tls/privkey.pem
ssl_dh = </etc/odb-mail/tls/dh.pem
disable_plaintext_auth = yes
auth_mechanisms = plain login
auth_username_format = %Lu
auth_verbose_passwords = no
auth_debug_passwords = no
first_valid_uid = 5000
last_valid_uid = 5000
mail_uid = vmail
mail_gid = vmail
mail_location = maildir:~/Maildir
mail_plugins = quota
mailbox_list_index = yes
passdb {
  driver = sql
  args = /etc/dovecot/odb-sql.conf.ext
}
userdb {
  driver = sql
  args = /etc/dovecot/odb-sql.conf.ext
}
namespace inbox {
  inbox = yes
  mailbox Drafts {
    auto = subscribe
    special_use = \Drafts
  }
  mailbox Sent {
    auto = subscribe
    special_use = \Sent
  }
  mailbox Trash {
    auto = subscribe
    special_use = \Trash
  }
  mailbox Junk {
    auto = subscribe
    special_use = \Junk
  }
}
service imap-login {
  inet_listener imap {
    port = 0
  }
  inet_listener imaps {
    port = 993
    ssl = yes
  }
}
service auth {
  unix_listener /var/spool/postfix/private/odb-auth {
    user = postfix
    group = postfix
    mode = 0600
  }
}
service auth-worker {
  user = dovecot
}
service lmtp {
  unix_listener /var/spool/postfix/private/odb-lmtp {
    user = postfix
    group = postfix
    mode = 0600
  }
}
protocol imap {
  mail_plugins = $mail_plugins imap_quota
}
protocol lmtp {
  postmaster_address = postmaster@@MX@
  lmtp_rcpt_check_quota = yes
}
plugin {
  quota = count:Mailbox quota
  quota_rule = *:storage=512M
  quota_grace = 0
}
```
Create `ops/mail/odb-sql.conf.ext`:

```text
driver = sqlite
connect = /var/lib/odb-mail/auth/db.sqlite
default_pass_scheme = ARGON2ID
password_query = SELECT address AS user, password FROM creds WHERE address = '%u' AND password IS NOT NULL
user_query = SELECT '/var/vmail/' || substr(address,instr(address,'@')+1) || '/' || substr(address,1,instr(address,'@')-1) AS home FROM creds WHERE address = '%u'
iterate_query = SELECT address AS username FROM creds
```

Install on the fresh mail-only configuration (do not include the stock system/PAM `passdb`): `sed "s/@MX@/$MX/g" ops/mail/dovecot.conf.in > /etc/dovecot/dovecot.conf && install -o root -g dovecot -m 0640 ops/mail/odb-sql.conf.ext /etc/dovecot/odb-sql.conf.ext && doveconf -n >/dev/null && systemctl restart dovecot`. The double `@` in the template is intentional: after replacing `@MX@`, the address is `postmaster@mx.…`. For the infrastructure hostname, use the exact postmaster/abuse aliases in step 14b. Neither is a tenant catch-all.

**Verify:** `doveconf -h protocols && test -S /var/spool/postfix/private/odb-lmtp && test -S /var/spool/postfix/private/odb-auth` → `imap lmtp` and exit 0. `doveadm user nobody@unhosted.invalid` must be user-not-found.

```bash
git add -- ops/mail/dovecot.conf.in ops/mail/odb-sql.conf.ext && git commit -m "feat(imap): use authenticated virtual maildirs and bounded quotas"
```

### 14d. Sign only authenticated aligned mail using the correct tenant key

**RED.** Fresh lab: `test -f /etc/rspamd/local.d/dkim_signing.conf && grep -Fq /var/lib/odb-mail/keys /etc/rspamd/local.d/dkim_signing.conf` → nonzero.

**GREEN.** Create `ops/mail/dkim_signing.conf`:

```text
sign_authenticated = true;
sign_local = false;
sign_inbound = false;
allow_username_mismatch = false;
allow_hdrfrom_mismatch = false;
allow_hdrfrom_multiple = false;
use_domain = "header";
selector = "odb1";
path = "/var/lib/odb-mail/keys/$domain.$selector.key";
```
Create `ops/mail/worker-proxy.inc`:

```text
bind_socket = "127.0.0.1:11332";
milter = yes;
upstream "local" {
  default = yes;
  self_scan = yes;
}
```
Create `ops/mail/rspamd.local.lua`:

```lua
-- A Roundcube setting is not authorization: also enforce header From on authenticated SMTP.
rspamd_config:register_symbol({
  name = 'ODB_AUTH_FROM', type = 'prefilter', priority = 20,
  callback = function(task)
    local user = task:get_user()
    if not user or user == '' then return end
    local from = task:get_from('mime') or {}
    if #from ~= 1 or not from[1].addr or from[1].addr:lower() ~= user:lower() then
      task:set_pre_result('reject', 'Use the authenticated mailbox in From', 'opendevbase')
    end
  end
})
```

Install: `install -m 0644 ops/mail/{dkim_signing.conf,worker-proxy.inc} /etc/rspamd/local.d/ && install -m 0644 ops/mail/rspamd.local.lua /etc/rspamd/rspamd.local.lua && rspamadm configtest && systemctl restart rspamd postfix`. The `path` is Rspamd interpolation, not shell interpolation. Do **not** install Lua over any operator-provided local rules. If the distribution does not load the site Lua hook or does not receive the milter auth macro, block release, do not bypass the submission policy. Dovecot/Postfix/Rspamd and Roundcube all use the full address.

**Verify:** `rspamadm configtest && systemctl is-active rspamd postfix dovecot` → `syntax OK` and `active` for all three; live test must prove aligned DKIM and sender binding, not just config parsing.

```bash
git add -- ops/mail/dkim_signing.conf ops/mail/worker-proxy.inc ops/mail/rspamd.local.lua && git commit -m "feat(dkim): sign aligned authenticated mail and enforce mailbox From"
```

### 15a. Give Roundcube a separate PHP pool and mailbox login, not panel SSO

**RED.** Fresh lab: `test -S /run/php/odb-roundcube.sock` → false. Before changing any config check that `dpkg-query -W roundcube-core php8.3-fpm` succeeds and that distro dbconfig-common initialized the separate Roundcube SQLite database. Never use the panel DB for Roundcube users/preferences.

**GREEN.** Create `ops/mail/roundcube.inc.php.in`:

```php
<?php
// Included AFTER the distro database configuration. No panel cookie or panel password.
$config['product_name'] = 'OpenDevBase Webmail';
$config['imap_host'] = 'ssl://@MX@:993';
$config['smtp_host'] = 'tls://@MX@:587';
$config['smtp_user'] = '%u';
$config['smtp_pass'] = '%p';
$config['imap_conn_options'] = ['ssl' => ['verify_peer'=>true, 'verify_peer_name'=>true, 'allow_self_signed'=>false]];
$config['smtp_conn_options'] = $config['imap_conn_options'];
$config['des_key'] = trim(file_get_contents('/etc/roundcube/odb-session.key'));
$config['enable_installer'] = false;
$config['auto_create_user'] = true;
$config['identities_level'] = 4;
$config['session_lifetime'] = 15;
$config['session_domain'] = '';
$config['imap_debug'] = false;
$config['smtp_debug'] = false;
$config['sql_debug'] = false;
$config['plugins'] = [];
```
Create `ops/mail/roundcube-pool.conf`:

```text
[odb-roundcube]
user = www-data
group = www-data
listen = /run/php/odb-roundcube.sock
listen.owner = caddy
listen.group = caddy
listen.mode = 0600
pm = ondemand
pm.max_children = 8
pm.process_idle_timeout = 15s
clear_env = yes
security.limit_extensions = .php
php_admin_flag[display_errors] = off
php_admin_flag[log_errors] = on
php_admin_flag[session.cookie_secure] = on
php_admin_flag[session.cookie_httponly] = on
php_admin_value[session.cookie_samesite] = Lax
```

Install on fresh Ubuntu (root in the checked-out repo; config already includes Debian’s dbconfig-common DSN). Set the session key **once**; `sudo -u www-data test -r` it, never print it. Roundcube holds the IMAP secret in an encrypted session while signed in; protect its database and encryption key independently. Panel tickets never enter Roundcube. Do not turn on IMAP/SMTP debugging or install the password/plugin/installer UI.

```bash
set -euo pipefail
: "${MX:?}"
test -s /etc/roundcube/config.inc.php
if ! test -e /etc/roundcube/odb-session.key; then (umask 077; openssl rand -hex 12 > /etc/roundcube/odb-session.key); fi
chown root:www-data /etc/roundcube/odb-session.key; chmod 0640 /etc/roundcube/odb-session.key
sed "s/@MX@/$MX/g" ops/mail/roundcube.inc.php.in > /etc/roundcube/odb.inc.php
chown root:www-data /etc/roundcube/odb.inc.php; chmod 0640 /etc/roundcube/odb.inc.php
python3 - <<'PY'
from pathlib import Path
p=Path('/etc/roundcube/config.inc.php'); text=p.read_text().rstrip(); line="require '/etc/roundcube/odb.inc.php';"
if line not in text:
    if '<?php' not in text: raise SystemExit('unexpected distro config')
    p.write_text(text.removesuffix('?>')+'\n'+line+'\n')
PY
php -l /etc/roundcube/config.inc.php && php -l /etc/roundcube/odb.inc.php
install -m 0644 ops/mail/roundcube-pool.conf /etc/php/8.3/fpm/pool.d/odb-roundcube.conf
php-fpm8.3 -t && systemctl reload php8.3-fpm
```


**Verify:** `test -S /run/php/odb-roundcube.sock && sudo -u www-data test -r /etc/roundcube/odb-session.key && stat -c "%U:%G %a" /run/php/odb-roundcube.sock` → `caddy:caddy 600`; full login still requires IMAP/TLS smoke test.

```bash
git add -- ops/mail/roundcube.inc.php.in ops/mail/roundcube-pool.conf && git commit -m "feat(roundcube): use isolated sessions and verified mail TLS"
```

### 15b. Serve real Roundcube on a separate origin, never arbitrary PHP files

**RED.** Before activating the new vhost in the lab, `curl -fsS "https://$WEBMAIL/" | grep -qi roundcube` must not match. Do not claim a generic PHP landing page is webmail.

**GREEN.** Create `ops/mail/webmail.caddy.in`:

```text
@WEBMAIL@ {
    root * @RCROOT@
    header Referrer-Policy no-referrer
    header X-Content-Type-Options nosniff
    header X-Frame-Options SAMEORIGIN
    @front path / /index.php
    handle @front {
        rewrite * /index.php
        php_fastcgi unix//run/php/odb-roundcube.sock
    }
    @asset {
        path /skins/* /program/js/* /program/resources/*
        path_regexp rc_asset (?i)\.(css|js|png|jpg|jpeg|gif|svg|ico|webp|woff2?|ttf|eot|map)$
    }
    handle @asset {
        file_server
    }
    handle {
        respond 404
    }
}
```

Install via the **existing** `/etc/caddy/odb-sites/*.caddy` import. Use a reserved non-tenant basename. Do not proxy any of the panel API into this origin. Verify the packaged front controller and static assets deterministically; fail if none of these supported layouts exist. Back up configuration; only install on an owned lab vhost.

```bash
set -euo pipefail
: "${WEBMAIL:?webmail provider FQDN}"
RCROOT=''; for dir in /var/lib/roundcube/public_html /var/lib/roundcube /usr/share/roundcube; do
  if test -f "$dir/index.php" && test -d "$dir/skins/elastic" && test -d "$dir/program/js"; then RCROOT=$dir; break; fi
done
test -n "$RCROOT"; sudo -u caddy test -r "$RCROOT/skins/elastic/meta.json" || sudo -u caddy test -x "$RCROOT/skins/elastic"
sed -e "s/@WEBMAIL@/$WEBMAIL/g" -e "s|@RCROOT@|$RCROOT|g" ops/mail/webmail.caddy.in > /etc/caddy/odb-sites/__webmail.tmp
chmod 0644 /etc/caddy/odb-sites/__webmail.tmp
mv /etc/caddy/odb-sites/__webmail.tmp /etc/caddy/odb-sites/__webmail.caddy
# Supply the already-installed Caddy environment for config interpolation.
set -a; . /etc/opendevbase/panel.env; set +a
caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy
curl -fsS "https://$WEBMAIL/" | grep -Eqi 'roundcube|rcmloginuser'
for path in /installer/ /config/config.inc.php /SQL/sqlite.initial.sql /vendor/autoload.php /program/include/iniset.php; do
  test "$(curl -sS -o /dev/null -w '%{http_code}' "https://$WEBMAIL$path")" = 404
done
```


**Verify:** `curl -sS -o /dev/null -w "%{http_code}" "https://$WEBMAIL/"` → `200` with a real Roundcube login form, rendered Elastic skin and no failing JS/CSS requests; if CSS/PHP layout differs, stop and correct the allowlist, never serve the entire installation directory.

```bash
git add -- ops/mail/webmail.caddy.in && git commit -m "feat(webmail): isolate the HTTPS Roundcube front controller"
```

### 16. Prove actual automatic DNS publication, not just a mock PATCH (3–5 minutes of edits)

**Files:** `ops/integration/dns_lab.py` (modify). Baseline `unshare -Urnm --propagation private -- python3 ops/integration/dns_lab.py` as an unprivileged Ubuntu user: existing A/NS proof, no mail success line. Extend the existing rootless integration check as below. The added real authorities/DB/signing-key assertions are the acceptance test for tasks 3–9; they are **not** a substitute for actual mail delivery. Install `python3-cryptography` with the existing DNS lab dependencies. Do not run this namespace harness as host root.

Edit `ops/integration/dns_lab.py` (apply this diff):

```diff
--- a/ops/integration/dns_lab.py
+++ b/ops/integration/dns_lab.py
@@ -105,4 +105,19 @@
         assert all(not api(ip,k,'GET','/zones') for ip,k in zip(IPS[1:],keys[1:]))
         provision(owner,cfg); provision(owner,cfg)
+        from maildns import reconcile as publish_mail
+        from mailkeys import public_key
+        from mailstore import catalog,stage,finish,listing
+        for sub in ('routes','auth'):
+            (work/sub).mkdir(); sqlite3.connect(work/sub/'db.sqlite').close()
+        p={'mx':'mx.edge.operator.test','ip':cfg['origin'],'pub':public_key(work/'lab.key',True)}
+        with catalog(work,init=True) as mail:
+            def stage_recipient(): stage(mail,owner['id'],domain,'support@'+domain)
+            try: publish_mail(other,cfg,p,lambda: (_ for _ in ()).throw(AssertionError('foreign claim staged')))
+            except ValueError: pass
+            else: raise AssertionError('foreign mail claim accepted')
+            publish_mail(owner,cfg,p,stage_recipient); publish_mail(owner,cfg,p)
+            finish(mail,owner['id'],'support@'+domain,'lab-only-unusable-hash')
+            assert listing(mail,owner['id'])==[{'address':'support@'+domain,'state':'ready'}]
+        print('PASS: real dual-authority MX/SPF/DKIM/DMARC/SOA publication and idempotent retry')
         import dns.query, dns.message, dns.flags
         for ip in IPS[1:]:
```

Run `unshare -Urnm --propagation private -- python3 ops/integration/dns_lab.py`. Expect both the new `PASS: real dual-authority MX/SPF/DKIM/DMARC/SOA publication and idempotent retry` and the existing UDP/TCP/A PASS line. If PDNS changes the SOA serial or TXT canonical representation unexpectedly, diagnose using the two test DBs; do not weaken the conflict check or ignore a failed authoritative response. Commit: `git add -- ops/integration/dns_lab.py && git commit -m "test(dns): exercise real mail RRsets on two authorities"`.

### 17a. Enable only the test installation; verify permissions, transport readiness and certificate lifecycle

Use this as a release checklist, **not** an installer for the development workstation. Add `"mail_enabled": true` as a JSON boolean to **the lab’s** `/etc/opendevbase/config.json`, retaining all existing keys. Broker reads it on each RPC. Deploy the new Angular build, `server/panel.js` and the new broker/modules together via `docs/ubuntu.md`; restart `odb-panel` after updating Fastify. Keep provider DNS APIs private. The browser cookie for the panel is `__Host-odb` and must not be forwarded to webmail. Roundcube’s DB stores preferences and encrypted session credentials, never authoritative mailbox provisioning.

```bash
# As operator; all variables refer only to the lab, and outputs below contain no credentials.
for svc in caddy php8.3-fpm postfix dovecot rspamd; do systemctl is-active "$svc"; done
sudo -u postfix test -r /var/lib/odb-mail/routes/db.sqlite
sudo -u dovecot test -r /var/lib/odb-mail/auth/db.sqlite
if sudo -u postfix test -r /var/lib/odb-mail/auth/db.sqlite; then exit 1; fi
if sudo -u www-data test -r /var/lib/opendevbase/state.db; then exit 1; fi
if sudo -u odb-panel test -r /var/lib/odb-mail/auth/db.sqlite; then exit 1; fi
openssl s_client -connect "$MX:993" -servername "$MX" -verify_hostname "$MX" -verify_return_error -brief </dev/null
openssl s_client -starttls smtp -connect "$MX:587" -servername "$MX" -verify_hostname "$MX" -verify_return_error -brief </dev/null
```

Expected: all services active; every permission assertion exits 0; certificate chain and hostname verification pass. Check the MTA's **actual** outbound v4, the host A, matching PTR/forward record, inbound/outbound TCP 25 and recipient storage limits before allowing public MX. No transparent use of a smarthost or IPv6: they invalidate the proposed SPF. Permit only 25 and 443 publicly unless intentionally providing authenticated mail clients; 993 and 587 may be restricted to the webmail host/lab client. Do not expose LMTP, PHP-FPM, Rspamd or its controller/Redis. Set fail2ban/ingress rate limiting, outbound abuse alerts, queue depth/disk/quota alerts, operator postmaster and abuse contact, and tested encrypted backups before multi-tenant public rollout. If port 25 or PTR control is unavailable, stop; do not claim internet delivery from local messages.

For the MX TLS client: configure its successful-renewal deploy hook to run `systemctl reload postfix dovecot`; rehearse renewal in staging and repeat both `openssl` checks. Caddy manages the separate webmail HTTPS certificate. No copying Caddy’s entire private key store to the mail daemons. Confirm `doveconf -n` has exactly the planned SQL passdb/userdb, the Caddy service is the only public HTTP listener and no distro Apache alias also exposes the installer. Verify sudo/audit/proxy configuration does not record the panel broker’s stdin, stdout or HTTP body. Never ask for a mailbox password in chat or log it in a screenshot, test failure, cron command, environment variable, process list or `swaks --auth-password ...`.

### 17b. Test the actual user journey (five short checks, plus DNS/cache wait)

1. Sign in to two separate panel browser profiles as tenants A and B; ensure one pending domain as well. Click **Webmail**. Only the owner’s live domain(s) are selectable. Without a verified domain show the onboarding explanation. As A create `support` for A’s domain with a unique disposable password entered only into the local form. Expect “ready” and **one** `support@A` after readback. Try creating it again with another lab password: reject; the original still authenticates. As B create `support@B` using a different password. Root/admin does not see these addresses unless operating outside the panel as trusted server root.
2. Use the tests in tasks 7–10 to prove B cannot use A’s site ID for list/create, including forged owner fields or an expired session. In the lab temporarily interrupt *only* the second test DNS API after preflight / first PATCH (or use the deterministic task-6 injection). Expect pending/failed, **never** a ready password on partial publication. Restore the API and retry; no duplicate mailbox, no key rotation and no new writes on the already-correct authority. Pre-existing foreign MX/TXT or stale delegation: fail with no DNS overwrite. Emit and inspect only aggregate states/counts, not auth rows. Re-run the existing site activation and HTTP website smoke after successful mail onboarding; DNS A and NS must not change.
3. Check public records for both real lab domains. Set `DOMAIN`, `NS1_IP`, `NS2_IP`, `MX` from inventory. For each authority run:

```bash
for n in "$NS1_IP" "$NS2_IP"; do for proto in +tcp +notcp; do
  for t in A NS SOA MX TXT; do dig @"$n" "$DOMAIN" "$t" "$proto" +norecurse +comments +answer; done
  dig @"$n" "odb1._domainkey.$DOMAIN" TXT "$proto" +norecurse +comments +answer
  dig @"$n" "_dmarc.$DOMAIN" TXT "$proto" +norecurse +comments +answer
done; done
dig "$MX" A +short; dig -x "$ORIGIN_IP" +short
```

Expected: `aa`, no truncation, sole MX `10 mx.<suffix>.`, sole SPF `v=spf1 ip4:<origin> -all`, valid DKIM with selector `odb1`, one `v=DMARC1; p=none`, intended apex A/NS, new SOA serial on both. Repeat using an independent recursive resolver after TTL. `postmap -q "$MAIL_A" sqlite:/etc/postfix/odb-addresses.cf` and `doveadm user -f home "$MAIL_A"` must return the full normalized address and `/var/vmail/<domain>/<local>` respectively. Nameserver records in the UI are not evidence of real publication.
4. Open **Roundcube webmail** from each tenant profile. Browser origin is `https://webmail.<suffix>/`, hint is full email address, not a panel impersonation link. Sign into A and B separately. Send one unique-subject message A→B using Roundcube Compose; B sees it in Inbox, A sees the sent copy in Sent, **not** B’s Inbox. Reply B→A and verify A receives the reply. Log out B; B cannot reopen the inbox without B’s credential, and this did not sign A out of the panel. Signed-in panel alone cannot read messages. In a third window the login page must not fetch inbox contents. Verify logout and cookie scope in browser devtools without exporting cookies. Test on mobile and in the dark sidebar; preserve normal routes, browser back and tool URLs. The Roundcube skin is an upstream application, not a reimplementation inside Angular.
5. From an authorized external SMTP client **without authentication** against the disposable MX port 25: `swaks --server "$MX" --port 25 --from "$EXTERNAL_A" --to "$EXTERNAL_B" --quit-after RCPT` with two approved **nonlocal** test domains → RCPT `5xx`, no DATA sent. A known virtual recipient should get RCPT `250`, a nonexistent one `5xx`. On 587 an unauthenticated remote recipient must fail; the AUTH capability must not be advertised before required TLS. Using the two controlled lab accounts, check authenticated A cannot submit envelope sender B and cannot submit header From B with envelope A (expected sender rejection / milter rejection; never send these tests to outsiders). Finally deliver ONE ordinary message through public port 25 from an independent approved sender to A and ONE from A to an independent controlled receiver. Inspect that receiver’s own `Authentication-Results`: `spf=pass`, `dkim=pass` (`d=A’s domain`, `s=odb1`) and `dmarc=pass`. No reputation or inbox-placement promise.

### 17c. Keep a repeatable real-delivery smoke test

Files: new `ops/integration/mail_delivery.py` and the already-installed lab dependencies. **RED capability gate:** before the mail stack exists the IMAPS/STARTTLS probes in 17a cannot both pass. This test is opt-in, *never* auto-discovered in unit CI. It sends two intentional messages **only between operator-owned disposable domains**. Standard Ubuntu client with trusted system CA and `python3-dkim`; the configured resolver must be able to validate the public DKIM lookup.

Create `ops/integration/mail_delivery.py`:

```python
"""Run on an authorized mail lab client. Prompts locally; never put passwords in argv."""
import getpass
import imaplib
import os
import smtplib
import ssl
import time
import uuid
from email.message import EmailMessage
import dkim

host=os.environ['MX']; a=os.environ['MAIL_A']; b=os.environ['MAIL_B']
assert a.split('@')[1]!=b.split('@')[1], 'use two separate owned lab domains'
pa=getpass.getpass('Mailbox A password: '); pb=getpass.getpass('Mailbox B password: ')
assert pa!=pb, 'use distinct temporary passwords'
context=ssl.create_default_context()

def inbox(user,pw):
    c=imaplib.IMAP4_SSL(host,993,ssl_context=context,timeout=10); c.login(user,pw)
    status,_=c.select('INBOX',readonly=True); assert status=='OK'; return c

def search(c,mid):
    c.noop(); status,ids=c.uid('search',None,'HEADER','Message-ID',mid); assert status=='OK'; return ids[0].split()

def smtp():
    s=smtplib.SMTP(host,587,timeout=15); s.ehlo(); s.starttls(context=context); s.ehlo(); return s

def deliver(src,pw,dst,dstpw):
    mid='<'+uuid.uuid4().hex+'@'+src.split('@')[1]+'>'
    m=EmailMessage(); m['From']=src; m['To']=dst; m['Message-ID']=mid; m['Subject']='OpenDevBase mail acceptance'; m.set_content('Disposable lab message.')
    with smtp() as s:
        s.login(src,pw); assert not s.send_message(m)
    with inbox(dst,dstpw) as c:
        for _ in range(30):
            ids=search(c,mid)
            if ids: break
            time.sleep(1)
        assert len(ids)==1, 'recipient did not get exactly one message'
        status,data=c.uid('fetch',ids[0],'(BODY.PEEK[])'); assert status=='OK'
        raw=next(item[1] for item in data if isinstance(item,tuple))
        assert dkim.verify(raw), 'DKIM signature did not verify against published selector'
        from email.parser import BytesParser
        sig=BytesParser().parsebytes(raw,headersonly=True)['DKIM-Signature']; assert sig
        tags=dict(v.strip().split('=',1) for v in str(sig).split(';') if '=' in v)
        assert tags['d'].lower()==src.split('@')[1].lower() and tags['s']=='odb1'
    with inbox(src,pw) as c: assert not search(c,mid), 'inboxes must be isolated'

deliver(a,pa,b,pb); deliver(b,pb,a,pa)
try:
    with inbox(b,pa): pass
except imaplib.IMAP4.error: pass
else: raise AssertionError('wrong mailbox credential was accepted')
print('PASS: TLS submission and IMAP both directions, distinct inboxes, tenant-aligned DKIM')
```

**Verify**: `export MX MAIL_A MAIL_B` after setting them to the lab MX and two actual ready mailbox addresses; `python3 ops/integration/mail_delivery.py`. Enter the distinct temporary credentials at the terminal prompts (not in chat). Expected last line `PASS: TLS submission and IMAP both directions, distinct inboxes, tenant-aligned DKIM`. This covers real protocol delivery; it supplements, not replaces, Roundcube Compose and external delivery. Commit `git add -- ops/integration/mail_delivery.py && git commit -m "test(mail): verify SMTP IMAP isolation and real DKIM signatures"`.

### 18. Ship the runbook, sudo policy and safe operator gate

1. `docs/webmail.md` (new): use `# OpenDevBase webmail operations` then copy **the operator instructions** from 14a–15b and 17a–17c into this file, in order. Keep exact commands and expected outputs. Link to the shipping files in `ops/mail/` instead of duplicating their templates; omit RED/git authoring instructions. Append the rollback, storage and rotation rules below. This must be usable without the plan present. `docs/ubuntu.md`: immediately after the unique heading `## Operator acceptance on your test domain` insert a blank line and `Optional mail hosting: follow [OpenDevBase webmail operations](webmail.md) on a fresh lab host. Web-only zones still contain only A, NS and SOA; opting into mail adds MX, SPF, DKIM and DMARC.` Update the paragraph containing `v1 generates apex A, NS and SOA only.` to qualify it with `before an owner provisions a mailbox.` In `README.md` before the unique `## Verify` heading insert `Webmail is optional. Open **Webmail** in the workspace sidebar to create mailboxes on your own verified domains; **Open Roundcube webmail** signs in with a mailbox credential. See [mail host installation and recovery](docs/webmail.md).` Keep the normal web-only install small.
2. `ops/opendevbase.sudoers`: replace `Defaults:odb-panel env_reset,!setenv,!use_pty` with `Defaults:odb-panel env_reset,!setenv,!use_pty,!log_input,!log_output`. Verify distro sudo supports both options using `visudo -cf ops/opendevbase.sudoers` → `parsed OK`; verify **effective** policy and host auditing before accepting any password. Preserve the one exact broker `api` command, no new sudo verbs or shell. Install via the existing Ubuntu procedure, never by editing unrestricted sudo policy.
3. Rollback paragraph for `docs/webmail.md`: “Disable new panel operations with `mail_enabled: false` and keep routing, IMAP, SMTP, signing keys and Roundcube running for existing mailboxes. This flag does not delete zones, records or stored mail. To withdraw service, schedule a maintenance window, snapshot the control DB, both mail catalogs, both authoritative zones, DKIM keys, Roundcube database/session key, Maildirs and queue consistently; export user mail. Restore only the previously captured tenant mail RRsets on both authorities with a fresh SOA serial and verify wire answers. Wait through old TTLs/SMTP retry windows and drain queued messages before stopping the old mail service. Never delete the entire zone or reset its website A/NS. Restore pending rows/keys/catalogs as one set; do not adopt stale keys or another owner’s Maildirs. Rehearse on a restore clone. Rotation requires a fresh selector and published public key, an overlap interval, tested signing switchover and delayed retirement; do not overwrite `odb1` on a live domain.”
4. Verification: `git diff --check`; `test -s docs/webmail.md && grep -Fq 'ops/integration/mail_delivery.py' docs/webmail.md && grep -Fq 'webmail.md' docs/ubuntu.md && visudo -cf ops/opendevbase.sudoers` → exit 0. Commit `git add -- docs/webmail.md docs/ubuntu.md README.md ops/opendevbase.sudoers && git commit -m "docs(mail): document optional mail rollout, credential handling and recovery"`.

## Final validation / release gates

Run independently from the repo root; do not let an early failing command hide another suite. Unit tests do not require live DNS or passwords. Run the rootless DNS suite and the live Ubuntu/SMTP/Roundcube suite separately.

```bash
PYTHONPATH=ops python3 -m unittest discover -s ops -p 'test_*.py' -v
node --test server/panel.test.js
node --test ops/integration/panel_flow.test.mjs
npm test -- --watch=false
npm run build
npm run ng -- build --configuration preview
bash ops/test-package.sh
bash ops/test-units.sh app && bash ops/test-units.sh proxy
node fixtures/hello/smoke.mjs
unshare -Urnm --propagation private -- python3 ops/integration/dns_lab.py
```

Expected: baseline suites remain green; new owner-denial, DNS conflict/retry, password, preview and UI tests pass; web-only mode works with no exposed mail credentials; sidebar/deep links, multi-domain expansion and admin promotion still work. Confirm the protected production page is `/#/webmail` rather than a new `/api` HTTP origin. QA the optional preview with `npm run preview` then visit `http://127.0.0.1:4300/?view=user#/webmail`: only live sample domain choices; create a local part, no external Roundcube link or real password required. After a reload test entries disappear. Direct Angular tests or preview alone do not establish that any real email was received. Do not ship as production-verified without 17a–17c.

## Tradeoffs, risks and open questions

- One shared webmail origin but independent full-address mailbox authentication. This is deliberately **not** one Roundcube process per tenant, and not panel SSO. The ability to provision a mailbox is not the right to read its owner’s inbox without a separate credential. Trust Ubuntu root as the host administrator; do not promise encryption from a host root user. Design any SSO change separately with short-lived, mailbox-scoped tokens, not a shared master password.
- Exclusive domain zone writers are an operational prerequisite. PowerDNS does not give the caller a distributed transaction across two hosts or guard external manual edits between GET and PATCH. Use the same per-zone lock for activation and mail creation; freeze other DNS writers. On drift fail closed and leave data untouched. This plan rejects customized zones rather than merging someone else’s MX/SPF/DKIM policy. Never publish multiple competing SPF records. DNS TTL and SMTP retries are real; tests must distinguish authoritative success from public propagation.
- Domain transfer/deletion, periodic domain-expiry enforcement and mailbox removal are not in the existing product. Before transferring or decommissioning a live domain, suspend mail auth/delivery explicitly and handle old mail/backups separately. Never hand an old Maildir to a new registrant. Hold a change window for IP/hostname/DKIM migrations; the stored intent refuses silent key or IP changes. Backups include **sensitive** hashes, mail and keys, encrypted with test-restored ACLs; do not copy sensitive data into test fixtures.
- IPv4-only, one direct-sending MX, no aliases/catch-alls or external sender SPF merge. Check provider port-25 policy, PTR control and reputation; if the operator requires an outbound relay, multi-MX failover or external mail provider, those are explicit future architecture changes, not hidden fallback. The 512 MiB per-box / 25 per-domain defaults must fit real disk capacity; cap inbound sizes, monitor spool, close public signup and apply abuse controls. Add self-service reset/recovery, deletion/retention policy, filtering tuning and advanced deliverability only after core acceptance.
- Gate package-specific syntax on the installed Ubuntu versions. Upgrading to Dovecot 2.4, different Roundcube options/layout or an image-based mail appliance needs its own compatibility run. Outstanding operator inputs: suffix, actual IPv4, renewable MX certificate/key, PTR, two authorities and two controlled mail domains, outbound permission, approved independent receiver, backup/abuse owner. No infrastructure names, recipient inboxes or success outputs have been invented for this plan.

**Planning verification only:** all edited source anchors were rechecked against the workspace, fenced Markdown was balanced, and proposed Python/JavaScript/TypeScript/shell syntax was checked in memory. No mail daemon, credentials, DNS, application test suite or integration was exercised in plan mode. Package-specific configuration checks and the public mail acceptance gates are intentionally deferred to execution.
