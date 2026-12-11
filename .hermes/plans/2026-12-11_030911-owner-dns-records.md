# Owner-managed DNS records in DNS settings (Cloudflare-style)

## Goal

An authenticated owner can open **DNS settings** for a domain they own and, like Cloudflare, see a table of DNS records and **add** (and remove) `A`, `AAAA`, `CNAME`, `TXT`, `MX`, `SRV` and `CAA` records; OpenDevBase publishes each change to both authoritative nameservers and refuses to touch the hosting and mail records it owns.

## Current context / assumptions

- Repo `C:\opendevbase`, branch `main`, HEAD `cc2a070`. Only `.gitattributes` is committed; `.hermes/`, `ops/`, `docs/`, `server/`, `src/`, config files and `fixtures/` are existing **untracked** work, not a blank repo. Never `git add .`, never clean the tree, never read or commit secrets.
- Stack: Angular 21 (standalone components, signals) → Fastify (`server/panel.js`) → one fixed sudo broker (`ops/broker.py`) that reads a JSON request on stdin and writes a JSON result on stdout. Zones are **PowerDNS** "Native" zones managed through the HTTP API (`ops/dnsops.py:api`, endpoints in `cfg['dns']`).
- Today **DNS settings** (`src/app/domain-tool-page.html`, `@case ('dns')`) only renders the two authoritative nameservers and a "Check delegation" button. There is **no** record management anywhere.
- Existing zone content is exactly: base `SOA`/`A`/`NS` (`ops/dnsops.py:_rrsets`) plus, if a mailbox was created, `MX` + 3 `TXT` (`ops/maildns.py:records`, driven by the `mail_intents` row). `ops/maildns.py:signature` canonicalises an RRset list and is reused as the correctness check everywhere.
- `ops/broker.py` validates `set(args) == set(PARAMS[op])` (exact field names), maps exceptions to a fixed `PUBLIC_ERRORS` allowlist, and derives the actor from the session token (`principal`) — never from request data. `ops/core.py:owned(db, actor, sid)` checks site **and** owner, so an admin is not an ownership bypass.
- `server/panel.js` has an exact `fields` allowlist and hand-written response validators; unexpected/extra response fields are stripped or rejected.
- `src/preview/backend.ts` is an in-memory fake for `npm run preview`; every op must be simulated there too.
- Tests: `npm test -- --watch=false` (Angular/vitest), `npm run test:panel` (`node --test server/panel.test.js`), `PYTHONPATH=ops python3 -m unittest ...` (needs `python3-dnspython`; run on Ubuntu/WSL, not the Windows host).
- Assumption: the domain is already **live** (`sites.live = 1`), so a verified zone exists on both authorities. DNS records are only editable on live domains; a pending domain still shows only nameservers + "Check delegation".
- Scope decisions (v1): record types `A, AAAA, CNAME, TXT, MX, SRV, CAA`; fixed `TTL 300` (no per-record TTL); **add** and **remove** only (edit = remove then add); the apex `A`, all `NS`/`SOA`, and (when mail is enabled) apex `MX` + `_dmarc`/`odb1._domainkey` `TXT` are immutable — owners add *additional* records. `MX`/`SRV` priority goes inside the content string (`"10 mail.example.com"`), so the transport stays 4 fields.
- Do not enable the feature for a domain that still uses an external mail provider without planning a migration (same rule the repo already states for mail).

## Architecture

Store owner records as **intent** in a new `dns_records` table (mirroring the `mail_intents` pattern), then converge the *whole* desired zone — base RRsets + mail RRsets + owner rows — onto both PowerDNS authorities with a diff-based `PATCH`, verifying an authoritative readback before committing the intent. Owner rows are merged into existing RRsets by name+type, so an apex `TXT` coexists with the platform's SPF record. The mail reconciler is changed from "reject anything that is not exactly base / base+mail" to "reject anything that is not exactly base+owner / base+mail+owner", which is a four-line overlay change, so mailboxes and custom records keep working together.

## Data model and invariants

1. `dns_records(id, site_id, name, type, content, ttl)` — `name` is the **lowercase FQDN with a trailing dot** (e.g. `www.shop.test.`); `content` is the canonical `dnspython` `to_text()` form; `ttl` is the constant `300`. `UNIQUE(site_id, name, type, content)` makes adds idempotent.
2. Owner rows never touch the SOA serial. The serial is `1` (base only) or `2` (mail present — exactly what `ops/maildns.py:records` already produces). Therefore a zone is byte-identical whether a mailbox or a custom record was added first.
3. Immutable for owners: `('@','SOA')`, `('@','NS')`, `('@','A')`, any apex `CNAME`, and — when a `mail_intents` row exists — `('@','MX')`, `('_dmarc','TXT')`, `('odb1._domainkey','TXT')`. A `CNAME` must be the only record at its name.
4. Every zone mutation takes the existing per-zone flock (`ops/mailops.py:zone_lock`) so it cannot interleave with mailbox provisioning, and every mutation fails closed on an unexpected zone (readback ≠ desired → `DNS conflict: operator review required` / `DNS publication pending`).
5. The DB row is written **only after** both authorities read back correctly; a retry recomputes from stored rows and therefore self-heals a crash between the DNS write and the commit.

## File map

- `ops/core.py` — add the `dns_records` table + index.
- `ops/dnsrecords.py` — **new**: naming/content validation, RRset merge, zone diff/converge, owner add/remove/list.
- `ops/maildns.py` — overlay owner rows in `reconcile` (new `rows` parameter).
- `ops/mailops.py` — pass stored rows through `create_box`/`recheck`.
- `ops/broker.py` — `dns-list`, `dns-add`, `dns-remove` RPCs, params, public errors, per-zone lock.
- `server/panel.js` — transport allowlist + response validator.
- `src/app/dns-records.ts` / `src/app/dns-records.html` — **new** record table + add form.
- `src/app/domain-tool-page.ts` / `.html`, `src/app/panel.html` — mount it under `@case ('dns')` and bubble session expiry.
- `src/preview/backend.ts` — simulate the three ops in memory.
- `README.md`, `docs/ubuntu.md` — document the feature and install the new module.
- Tests: `ops/test_dns_records.py`, `ops/test_dns_converge.py`, `ops/test_dns_mail.py`, `ops/test_dns_rpc.py`, `server/panel.test.js`, `src/app/dns-records.spec.ts`, `src/app/panel.spec.ts`, `src/preview/backend.spec.ts`.

## Execution rules

For each task: run the **RED** command, see the stated failure, apply only that task's **GREEN** code, run the verify command, then commit with the given message. Frontend and Python toolchains differ: run Python tasks on the Ubuntu lab (`PYTHONPATH=ops python3 -m unittest ...`), and the JS/Angular tasks on this host (`node --test server/panel.test.js`, `npm test -- --watch=false`). Do not run the Python DNS suite on Windows without `dnspython`; if it cannot be installed, state that instead of claiming a pass.

---

## Task 1 — Store owner records, validate names and content (no network)

**Files:** `ops/core.py` (edit), `ops/dnsrecords.py` (new), `ops/test_dns_records.py` (new).

**RED.** Create `ops/test_dns_records.py`:

```python
import unittest

from core import connect, reserve
from dnsrecords import content, fqdn, relative, stored

SITE = {'id': 'a' * 32, 'name': 'shop.test', 'live': 1}


class Naming(unittest.TestCase):
    def test_relative_and_fqdn_round_trip(self):
        self.assertEqual(fqdn(SITE, '@'), 'shop.test.')
        self.assertEqual(fqdn(SITE, ''), 'shop.test.')
        self.assertEqual(fqdn(SITE, 'WWW'), 'www.shop.test.')
        self.assertEqual(fqdn(SITE, 'mail.shop.test'), 'mail.shop.test.')
        self.assertEqual(fqdn(SITE, '*.shop.test'), '*.shop.test.')
        self.assertEqual(relative(SITE, 'shop.test.'), '@')
        self.assertEqual(relative(SITE, 'www.shop.test.'), 'www')

    def test_invalid_names_are_rejected(self):
        for bad in ('a..b', 'x y', 'sub.*.shop.test', 'x' * 100):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                fqdn(SITE, bad)
        with self.assertRaises(ValueError):
            relative(SITE, 'other.test.')

    def test_content_is_canonical_or_rejected(self):
        self.assertEqual(content('A', '192.0.2.7'), '192.0.2.7')
        self.assertEqual(content('AAAA', '2001:db8::1'), '2001:db8::1')
        self.assertEqual(content('MX', '10 mail.shop.test'), '10 mail.shop.test.')
        self.assertEqual(content('CNAME', 'target.shop.test'), 'target.shop.test.')
        self.assertEqual(content('TXT', 'hello world'), '"hello world"')
        for kind, bad in (('A', 'not-an-address'), ('MX', 'mail.shop.test'),
                          ('SRV', 'not-an-srv'), ('TXT', 'x' * 300)):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                content(kind, bad)


class Storage(unittest.TestCase):
    def test_rows_are_scoped_to_their_site(self):
        db = connect(':memory:')
        self.addCleanup(db.close)
        site = reserve(db, 'odb-a', 'shop.test', ['test'], 'edge.test')
        with db:
            db.execute('INSERT INTO dns_records(site_id,name,type,content,ttl) VALUES(?,?,?,?,?)',
                       (site['id'], 'www.shop.test.', 'A', '192.0.2.7', 300))
            db.execute('INSERT INTO dns_records(site_id,name,type,content,ttl) VALUES(?,?,?,?,?)',
                       (site['id'], 'www.shop.test.', 'A', '192.0.2.7', 300))  # UNIQUE: ignored
        self.assertEqual([(r['name'], r['type'], r['ttl']) for r in stored(db, site['id'])],
                         [('www.shop.test.', 'A', 300)])
        self.assertEqual(stored(db, 'other-site'), [])
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_dns_records -v` → expect `ModuleNotFoundError: No module named 'dnsrecords'`.

**GREEN.**

Edit `ops/core.py` (apply this diff):

```diff
--- a/ops/core.py
+++ b/ops/core.py
@@ -27,4 +27,11 @@
         CREATE TABLE IF NOT EXISTS mail_intents(site_id TEXT PRIMARY KEY, mx TEXT NOT NULL, ip TEXT NOT NULL, pub TEXT NOT NULL);
+        CREATE TABLE IF NOT EXISTS dns_records(
+            id INTEGER PRIMARY KEY AUTOINCREMENT, site_id TEXT NOT NULL,
+            name TEXT NOT NULL, type TEXT NOT NULL, content TEXT NOT NULL,
+            ttl INTEGER NOT NULL, UNIQUE(site_id, name, type, content)
+        );
+        CREATE INDEX IF NOT EXISTS dns_records_by_site ON dns_records(site_id);
     """)
     return db
```

Create `ops/dnsrecords.py`:

```python
"""Owner-managed DNS records merged onto a verified hosting zone.

The hosting base RRsets (SOA, NS and the apex A) and any mail RRsets stay under
broker control; owner rows are stored locally and converged onto both authorities.
"""
import ipaddress
import re

import dns.exception
import dns.rdata

from core import owned, servers
from dnsops import _rrsets, api, referral

TTL = 300
MAX_RECORDS = 100
TYPES = ('A', 'AAAA', 'CNAME', 'TXT', 'MX', 'SRV', 'CAA')
HOSTED = {('@', 'SOA'), ('@', 'NS'), ('@', 'A')}
MAILED = {('@', 'MX'), ('_dmarc', 'TXT'), ('odb1._domainkey', 'TXT')}
_LABEL = r'[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?'


def relative(site, fq):
    zone = site['name'] + '.'
    name = fq.lower()
    if name == zone:
        return '@'
    if name.endswith('.' + zone):
        return name[:-(len(zone) + 1)]
    raise ValueError('invalid record name')


def fqdn(site, name):
    zone = site['name']
    name = (name or '').strip().lower().rstrip('.')
    if name in ('', '@', zone):
        return zone + '.'
    if name.endswith('.' + zone):
        name = name[:-(len(zone) + 1)]
    labels = name.split('.')
    if (len(name) > 200 or not labels or any(label == '*' for label in labels[:-1])
            or any(label != '*' and not re.fullmatch(_LABEL, label) for label in labels)):
        raise ValueError('invalid record name')
    return name + '.' + zone + '.'


def content(kind, value):
    value = (value or '').strip()
    if kind == 'TXT':
        if len(value) > 255:
            raise ValueError('invalid record content')
        value = '"' + value.strip('"').replace('\\', '\\\\').replace('"', '\\"') + '"'
    try:
        record = dns.rdata.from_text('IN', kind, value)
    except (dns.exception.DNSException, ValueError):
        raise ValueError('invalid record content')
    return record.to_text()


def stored(db, sid):
    return [dict(row) for row in db.execute(
        'SELECT id, name, type, content, ttl FROM dns_records WHERE site_id=? ORDER BY id', (sid,))]
```

**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_dns_records -v` → `OK`.

```bash
git add -- ops/core.py ops/dnsrecords.py ops/test_dns_records.py && git commit -m "feat(dns): store owner records with validated relative names"
```

---

## Task 2 — Build the desired zone and converge it onto both authorities

**Files:** `ops/dnsrecords.py` (append), `ops/test_dns_converge.py` (new).

**RED.** Create `ops/test_dns_converge.py`:

```python
import copy
import unittest
from unittest.mock import patch

from core import servers
from dnsops import _rrsets
from dnsrecords import converge, zone

SITE = {'id': 'a' * 32, 'name': 'shop.test', 'live': 1}
CFG = {'suffix': 'edge.test', 'origin': '192.0.2.20', 'dns': ['a', 'b'], 'ns_ipv4': []}
ROW = {'name': 'www.shop.test.', 'type': 'A', 'content': '192.0.2.7', 'ttl': 300}


class Converge(unittest.TestCase):
    def setUp(self):
        self.base = _rrsets('shop.test.', servers(SITE, 'edge.test'), 'edge.test', '192.0.2.20')
        self.zones = {k: {'name': 'shop.test.', 'kind': 'Native', 'rrsets': copy.deepcopy(self.base)}
                      for k in CFG['dns']}

    def api(self, writes):
        def call(endpoint, path, payload=None, *, method=None):
            if method == 'PATCH':
                writes.append(endpoint)
                index = {(r['name'].lower(), r['type']): {k: v for k, v in r.items() if k != 'changetype'}
                         for r in self.zones[endpoint]['rrsets']}
                for rr in payload['rrsets']:
                    index[(rr['name'].lower(), rr['type'])] = {k: v for k, v in rr.items() if k != 'changetype'}
                self.zones[endpoint]['rrsets'] = list(index.values())
                return None
            return self.zones[endpoint]
        return call

    def test_one_changed_rrset_is_replaced_on_both_authorities(self):
        after = zone(SITE, CFG, [ROW])
        pays = []
        def api(endpoint, path, payload=None, *, method=None):
            if method == 'PATCH':
                pays.append((endpoint, {r['type'] for r in payload['rrsets']},
                             all(r['changetype'] == 'REPLACE' for r in payload['rrsets'])))
            return self.api([])(endpoint, path, payload, method=method)
        with patch('dnsrecords.api', side_effect=api), patch('dnsrecords.referral') as referral:
            converge(SITE, CFG, self.base, after)
            referral.assert_called_once()
        self.assertEqual(pays, [('a', {'A'}, True), ('b', {'A'}, True)])
        self.assertEqual(self.zones['a']['rrsets'], self.zones['b']['rrsets'])

    def test_conflict_on_one_authority_writes_nothing_then_retry_repairs(self):
        after = zone(SITE, CFG, [ROW])
        writes = []
        with patch('dnsrecords.api', side_effect=self.api(writes)), patch('dnsrecords.referral'):
            self.zones['b']['rrsets'][1]['records'][0]['content'] = '192.0.2.99'
            with self.assertRaisesRegex(ValueError, 'DNS conflict'):
                converge(SITE, CFG, self.base, after)
            self.assertEqual(writes, [])
            self.zones['b']['rrsets'] = copy.deepcopy(after)
            converge(SITE, CFG, self.base, after)
        self.assertEqual(writes, ['a'])

    def test_already_published_zone_is_not_rewritten(self):
        after = zone(SITE, CFG, [ROW])
        for endpoint in CFG['dns']:
            self.zones[endpoint]['rrsets'] = copy.deepcopy(after)
        writes = []
        with patch('dnsrecords.api', side_effect=self.api(writes)), patch('dnsrecords.referral'):
            converge(SITE, CFG, self.base, after)
        self.assertEqual(writes, [])

    def test_unverified_readback_reports_publication_pending(self):
        after = zone(SITE, CFG, [ROW])
        with patch('dnsrecords.api', side_effect=lambda endpoint, path, payload=None, *, method=None: self.zones[endpoint]), \
             patch('dnsrecords.referral'), self.assertRaisesRegex(ValueError, 'publication pending'):
            converge(SITE, CFG, self.base, after)
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_dns_converge -v` → expect `ImportError: cannot import name 'converge'`.

**GREEN.** Append to `ops/dnsrecords.py`:

```python
def merge(rrsets, rows):
    merged = [dict(rr, records=[dict(v) for v in rr['records']]) for rr in rrsets]
    index = {(rr['name'].lower(), rr['type']): rr for rr in merged}
    for row in rows:
        key = (row['name'].lower(), row['type'])
        rr = index.get(key)
        if rr is None:
            rr = {'name': row['name'], 'type': row['type'], 'ttl': row['ttl'], 'records': []}
            index[key] = rr
            merged.append(rr)
        rr['records'].append({'content': row['content'], 'disabled': False})
    return merged


def zone(site, cfg, rows=(), profile=None):
    """The complete desired RRset list: hosting base, optional mail RRsets, then owner rows.

    `ops/maildns.py:records` bumps the SOA serial for a mail zone; `_rrsets` leaves it at 1.
    Owner rows never change the serial, so the zone is identical regardless of arrival order.
    """
    fq = site['name'] + '.'
    base = _rrsets(fq, servers(site, cfg['suffix']), cfg['suffix'],
                   str(ipaddress.IPv4Address(cfg['origin'])))
    if profile is not None:
        from maildns import records
        base = records(site, base, profile)
    return merge(base, rows)


def changes(before, after):
    from maildns import signature
    old = {(rr['name'].lower(), rr['type']): rr for rr in before}
    new = {(rr['name'].lower(), rr['type']): rr for rr in after}
    result = []
    for key in sorted(set(old) | set(new)):
        if signature([old[key]] if key in old else []) == signature([new[key]] if key in new else []):
            continue
        if key in new:
            result.append({**new[key], 'changetype': 'REPLACE'})
        else:
            result.append({'name': key[0], 'type': key[1], 'changetype': 'DELETE'})
    return result


def converge(site, cfg, before, after, before_write=None):
    """Replace exactly the RRsets that differ between `before` and `after`; verify both authorities."""
    from maildns import signature
    referral(site, cfg)
    fq = site['name'] + '.'
    prior, want = signature(before), signature(after)

    def state(endpoint):
        current = api(endpoint, '/' + fq)
        if current['name'].lower() != fq or current['kind'] != 'Native' or current.get('dnssec'):
            raise ValueError('DNS conflict: operator review required')
        value = signature(current['rrsets'])
        if value not in (prior, want):
            raise ValueError('DNS conflict: operator review required')
        return value

    todo = [endpoint for endpoint in cfg['dns'] if state(endpoint) == prior]  # read BOTH before any write
    patch = changes(before, after)
    if todo and patch and before_write:
        before_write()
    for endpoint in todo:
        if patch:
            api(endpoint, '/' + fq, {'rrsets': patch}, method='PATCH')
    for endpoint in cfg['dns']:
        if state(endpoint) != want:
            raise ValueError('DNS publication pending')
```

**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_dns_converge -v` → `OK` (4 tests).

```bash
git add -- ops/dnsrecords.py ops/test_dns_converge.py && git commit -m "feat(dns): converge only the changed RRsets and verify an authoritative readback"
```

---

## Task 3 — Owner add/remove/list with the protected-name rules

**Files:** `ops/dnsrecords.py` (append), `ops/test_dns_records.py` (append).

**RED.** Append to `ops/test_dns_records.py`:

```python
from unittest.mock import patch

from dnsrecords import add, listing, live_site, remove

CFG = {'suffix': 'edge.test', 'origin': '192.0.2.20'}


class Owner(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        self.site = reserve(self.db, 'odb-a', 'shop.test', ['test'], 'edge.test')
        with self.db:
            self.db.execute('UPDATE sites SET live=1 WHERE id=?', (self.site['id'],))

    def test_hosting_mail_apex_and_cname_rules(self):
        for name, kind, value in (('@', 'A', '192.0.2.1'), ('@', 'NS', 'ns.other.test'),
                                  ('@', 'SOA', 'x'), ('@', 'CNAME', 'target.shop.test')):
            with self.subTest(name=name, kind=kind), patch('dnsrecords.converge'), self.assertRaises(ValueError):
                add(self.db, self.site, CFG, name, kind, value)
        with patch('dnsrecords.converge'):
            add(self.db, self.site, CFG, 'www', 'A', '192.0.2.7')
            with self.assertRaises(ValueError):
                add(self.db, self.site, CFG, 'www', 'CNAME', 'target.shop.test')
            add(self.db, self.site, CFG, 'blog', 'CNAME', 'target.shop.test')
            with self.assertRaises(ValueError):
                add(self.db, self.site, CFG, 'blog', 'TXT', 'x')
            add(self.db, self.site, CFG, 'www', 'A', '192.0.2.7')  # idempotent, no second publish
            with self.db:
                self.db.execute('INSERT INTO mail_intents VALUES(?,?,?,?)',
                                (self.site['id'], 'mx.edge.test', '192.0.2.20', 'k'))
            for name, kind in (('@', 'MX'), ('_dmarc', 'TXT'), ('odb1._domainkey', 'TXT')):
                with self.assertRaises(ValueError):
                    add(self.db, self.site, CFG, name, kind, 'x')
        self.assertEqual(len(stored(self.db, self.site['id'])), 2)

    def test_listing_uses_relative_names_and_remove_is_owner_scoped(self):
        with patch('dnsrecords.converge'):
            add(self.db, self.site, CFG, 'www', 'A', '192.0.2.7')
            add(self.db, self.site, CFG, 'shop.test', 'TXT', 'verify=abc')
        data = listing(self.db, self.site)
        self.assertEqual([(r['type'], r['name'], r['ttl']) for r in data['records']],
                         [('A', 'www', 300), ('TXT', '@', 300)])
        keep = data['records'][0]['id']
        with patch('dnsrecords.converge'):
            remove(self.db, self.site, CFG, data['records'][1]['id'])
        self.assertEqual([r['id'] for r in listing(self.db, self.site)['records']], [keep])
        with self.assertRaises(ValueError):
            remove(self.db, self.site, CFG, data['records'][1]['id'])
        with self.assertRaises(ValueError):
            remove(self.db, self.site, CFG, 'not-a-number')

    def test_pending_domains_have_no_zone_to_edit(self):
        with self.db:
            self.db.execute('UPDATE sites SET live=0 WHERE id=?', (self.site['id'],))
        with self.assertRaisesRegex(ValueError, 'activate DNS'):
            live_site(self.db, 'odb-a', self.site['id'])
        with self.assertRaises(PermissionError):
            live_site(self.db, 'root', self.site['id'])
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_dns_records -v` → expect `ImportError: cannot import name 'add'`.

**GREEN.** Append to `ops/dnsrecords.py`:

```python
def live_site(db, actor, sid):
    site = owned(db, actor, sid)
    if not site['live']:
        raise ValueError('activate DNS first')
    return site


def listing(db, site):
    return {'records': [{'id': str(row['id']), 'name': relative(site, row['name']), 'type': row['type'],
                         'content': row['content'], 'ttl': row['ttl']}
                        for row in stored(db, site['id'])]}


def profile(db, site, cfg):
    if not db.execute('SELECT 1 FROM mail_intents WHERE site_id=?', (site['id'],)).fetchone():
        return None
    from mailops import profile as mail_profile
    from mailstore import ROOT
    return mail_profile(db, site, cfg, ROOT / 'keys')


def editable(db, site, site_fqdn, kind):
    rel = relative(site, site_fqdn)
    if (rel, kind) in HOSTED:
        raise ValueError('hosting records are managed automatically')
    if kind == 'CNAME' and rel == '@':
        raise ValueError('a CNAME cannot be the zone apex')
    if (rel, kind) in MAILED and db.execute(
            'SELECT 1 FROM mail_intents WHERE site_id=?', (site['id'],)).fetchone():
        raise ValueError('mail records are managed automatically')


def clash(db, site, site_fqdn, kind):
    others = db.execute('SELECT type FROM dns_records WHERE site_id=? AND name=? AND type<>?',
                        (site['id'], site_fqdn, kind)).fetchall()
    if kind == 'CNAME' and others:
        raise ValueError('a CNAME must be the only record at its name')
    if kind != 'CNAME' and any(row['type'] == 'CNAME' for row in others):
        raise ValueError('a CNAME must be the only record at its name')


def add(db, site, cfg, name, kind, value):
    if kind not in TYPES:
        raise ValueError('unsupported record type')
    site_fqdn = fqdn(site, name)
    editable(db, site, site_fqdn, kind)
    value = content(kind, value)
    clash(db, site, site_fqdn, kind)
    rows = stored(db, site['id'])
    if len(rows) >= MAX_RECORDS:
        raise ValueError('DNS record limit reached')
    if any(row['name'] == site_fqdn and row['type'] == kind and row['content'] == value for row in rows):
        return  # idempotent retry: already stored and already published
    mail = profile(db, site, cfg)
    row = {'name': site_fqdn, 'type': kind, 'content': value, 'ttl': TTL}
    converge(site, cfg, zone(site, cfg, rows, mail), zone(site, cfg, rows + [row], mail))
    with db:
        db.execute('INSERT OR IGNORE INTO dns_records(site_id, name, type, content, ttl) VALUES(?,?,?,?,?)',
                   (site['id'], site_fqdn, kind, value, TTL))


def remove(db, site, cfg, ident):
    if not str(ident).isdigit():
        raise ValueError('unknown record')
    rows = stored(db, site['id'])
    row = next((item for item in rows if item['id'] == int(ident)), None)
    if row is None:
        raise ValueError('unknown record')
    mail = profile(db, site, cfg)
    converge(site, cfg, zone(site, cfg, rows, mail),
             zone(site, cfg, [item for item in rows if item['id'] != row['id']], mail))
    with db:
        db.execute('DELETE FROM dns_records WHERE id=? AND site_id=?', (row['id'], site['id']))
```

Note: `remove` converges first and deletes the row second, so a failed publish leaves the DB and DNS agreeing on the old state; `add` inserts the row only after a verified readback. Both retries recompute from stored rows and self-heal.

**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_dns_records -v` → `OK` (6 tests).

```bash
git add -- ops/dnsrecords.py ops/test_dns_records.py && git commit -m "feat(dns): let owners add and remove their own records beside the hosted ones"
```

---

## Task 4 — Keep owner records when a mailbox is provisioned

**Files:** `ops/maildns.py` (edit), `ops/mailops.py` (edit), `ops/test_dns_mail.py` (new), `ops/test_mail_create.py` (edit).

Why: `ops/maildns.py:reconcile` currently accepts only the exact base zone or the exact base+mail zone, so a domain that already has owner records would fail with `mail DNS conflict`, and its `PATCH` of the apex `TXT` RRset would drop an owner `TXT`. Overlaying the stored rows on both the "before" and "after" signatures fixes both.

**RED.** Create `ops/test_dns_mail.py`:

```python
import unittest
from unittest.mock import patch

from core import servers
from dnsops import _rrsets
from maildns import reconcile

SITE = {'id': 'a' * 32, 'name': 'shop.test'}
CFG = {'suffix': 'edge.test', 'origin': '192.0.2.20', 'dns': ['a', 'b'], 'ns_ipv4': []}
PROFILE = {'mx': 'mx.edge.test', 'ip': '192.0.2.20', 'pub': 'AbCd'}
ROWS = [{'name': 'www.shop.test.', 'type': 'A', 'content': '192.0.2.7', 'ttl': 300},
        {'name': 'shop.test.', 'type': 'TXT', 'content': '"owner=1"', 'ttl': 300}]


def owner_zone():
    zone = [dict(r, records=[dict(v) for v in r['records']])
            for r in _rrsets('shop.test.', servers(SITE, 'edge.test'), 'edge.test', '192.0.2.20')]
    from dnsrecords import merge
    return merge(zone, ROWS)


class Overlay(unittest.TestCase):
    def test_mail_reconcile_accepts_and_preserves_owner_records(self):
        zones = {k: {'name': 'shop.test.', 'kind': 'Native', 'rrsets': owner_zone()} for k in CFG['dns']}
        writes = []
        def api(endpoint, path, payload=None, *, method=None):
            if method == 'PATCH':
                writes.append(endpoint)
                index = {(r['name'].lower(), r['type']): {k: v for k, v in r.items() if k != 'changetype'}
                         for r in zones[endpoint]['rrsets']}
                for rr in payload['rrsets']:
                    index[(rr['name'].lower(), rr['type'])] = {k: v for k, v in rr.items() if k != 'changetype'}
                zones[endpoint]['rrsets'] = list(index.values())
                return None
            return zones[endpoint]
        with patch('maildns.api', side_effect=api), patch('maildns.referral'), patch('maildns.wire_check') as wire:
            reconcile(SITE, CFG, PROFILE, None, ROWS)
            self.assertEqual(writes, ['a', 'b'])
            apex = next(r for r in zones['a']['rrsets']
                        if r['name'].lower() == 'shop.test.' and r['type'] == 'TXT')
            contents = [v['content'] for v in apex['records']]
            self.assertIn('"owner=1"', contents)
            self.assertTrue(any('v=spf1' in value for value in contents))
            wire.assert_called_once()
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_dns_mail -v` → expect `TypeError: reconcile() got an unexpected keyword argument 'rows'`.

**GREEN.** Edit `ops/maildns.py` (apply this diff):

```diff
--- a/ops/maildns.py
+++ b/ops/maildns.py
@@
-def reconcile(site,cfg,profile,before_write=None):
+def reconcile(site,cfg,profile,before_write=None,rows=()):
     referral(site,cfg)
     fq=site['name']+'.'; base=_rrsets(fq,servers(site,cfg['suffix']),cfg['suffix'],cfg['origin'])
-    desired=records(site,base,profile); before,after=signature(base),signature(desired)
+    desired=records(site,base,profile)
+    from dnsrecords import merge
+    base,desired=merge(base,rows),merge(desired,rows)
+    before,after=signature(base),signature(desired)
```

Edit `ops/mailops.py` (apply these diffs):

```diff
--- a/ops/mailops.py
+++ b/ops/mailops.py
@@
-            reconcile(s,cfg,p,prepare)
+            from dnsrecords import stored
+            reconcile(s,cfg,p,prepare,rows=stored(db,s['id']))
```

```diff
--- a/ops/mailops.py
+++ b/ops/mailops.py
@@
-    reconcile(site,cfg,profile(db,site,cfg,root/'keys'))
+    from dnsrecords import stored
+    reconcile(site,cfg,profile(db,site,cfg,root/'keys'),rows=stored(db,site['id']))
```

Edit `ops/test_mail_create.py` (apply this diff) so its mocks accept the new keyword:

```diff
--- a/ops/test_mail_create.py
+++ b/ops/test_mail_create.py
@@
-        def failed(site,c,p,stage): stage(); raise ValueError('mail DNS publication pending')
+        def failed(site,c,p,stage,*args,**kwargs): stage(); raise ValueError('mail DNS publication pending')
@@
-            dns.side_effect=lambda s,c,p,stage: stage()
+            dns.side_effect=lambda s,c,p,stage,*args,**kwargs: stage()
```

**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_dns_mail ops.test_mail_converge ops.test_mail_create ops.test_mail_recheck -v` → `OK` (owner records preserved, and the existing mail suite still green).

```bash
git add -- ops/maildns.py ops/mailops.py ops/test_dns_mail.py ops/test_mail_create.py && git commit -m "feat(dns): keep owner records through mailbox provisioning"
```

---

## Task 5 — Expose the three RPCs through the broker

**Files:** `ops/broker.py` (edit), `ops/test_dns_rpc.py` (new).

**RED.** Create `ops/test_dns_rpc.py`:

```python
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from broker import rpc
from core import connect, issue, reserve


class DnsRpc(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO users VALUES('odb-a','user')")
        self.cfg = {'suffix': 'edge.test', 'origin': '192.0.2.20', 'dns': ['a', 'b'],
                    'parents': {'test': ['192.0.2.1']}, 'ns_ipv4': []}
        self.site = reserve(self.db, 'odb-a', 'shop.test', ['test'], 'edge.test')
        now = int(time.time())
        self.user = issue(self.db, 'odb-a', 'session', now)
        self.root = issue(self.db, 'root', 'session', now)
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.patch = patch('broker.STATE', self.state)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def call(self, op, token, **args):
        return rpc(self.db, self.cfg, {'op': op, 'token': token, 'args': args})

    def test_records_require_an_owned_live_site(self):
        payload = {'id': self.site['id'], 'name': 'www', 'type': 'A', 'content': '192.0.2.7'}
        with patch('dnsrecords.converge'):
            with self.assertRaises(PermissionError):
                self.call('dns-add', self.root, **payload)
            with self.assertRaisesRegex(ValueError, 'activate DNS'):
                self.call('dns-add', self.user, **payload)
            with self.db:
                self.db.execute('UPDATE sites SET live=1 WHERE id=?', (self.site['id'],))
            self.call('dns-add', self.user, **payload)
        records = self.call('dns-list', self.user, id=self.site['id'])['records']
        self.assertEqual([(r['name'], r['type'], r['ttl']) for r in records], [('www', 'A', 300)])
        with patch('dnsrecords.converge'):
            self.call('dns-remove', self.user, id=self.site['id'], record=records[0]['id'])
        self.assertEqual(self.call('dns-list', self.user, id=self.site['id'])['records'], [])

    def test_unknown_operation_fields_are_rejected(self):
        with self.assertRaises(ValueError):
            self.call('dns-add', self.user, id=self.site['id'], name='www', type='A',
                      content='192.0.2.7', zone='other.test')
```

Run `PYTHONPATH=ops python3 -m unittest ops.test_dns_rpc -v` → expect `ValueError: unknown operation`.

**GREEN.** Edit `ops/broker.py` (apply these diffs):

```diff
--- a/ops/broker.py
+++ b/ops/broker.py
@@
-PARAMS = {'mail-list': ('id',), 'mail-create': ('id','local','password'), 'login': ('ticket',), 'status': (), 'logout': (), 'create': ('name', 'key'),
+PARAMS = {'mail-list': ('id',), 'mail-create': ('id','local','password'), 'dns-list': ('id',), 'dns-add': ('id','name','type','content'), 'dns-remove': ('id','record'), 'login': ('ticket',), 'status': (), 'logout': (), 'create': ('name', 'key'),
           'role': ('name', 'role'), 'add': ('domain',), 'activate': ('id',), 'deploy': ('id', 'repo')}
```

```diff
--- a/ops/broker.py
+++ b/ops/broker.py
@@
         if op == 'mail-create':
             from mailops import create_box
             result=create_box(db,cfg,STATE,token,args['id'],args['local'],args['password'])
             syslog.syslog(syslog.LOG_NOTICE,f'OpenDevBase actor={actor} op=mail-create')
             return result
+        if op == 'dns-list':
+            from dnsrecords import listing, live_site
+            return listing(db, live_site(db, actor, args['id']))
+        if op in ('dns-add', 'dns-remove'):
+            from dnsrecords import add as add_record, live_site, remove as remove_record
+            from mailops import zone_lock
+            site = live_site(db, actor, args['id'])
+            with zone_lock(STATE, site):  # cannot interleave with mailbox provisioning
+                if op == 'dns-add':
+                    add_record(db, site, cfg, args['name'], args['type'], args['content'])
+                else:
+                    remove_record(db, site, cfg, args['record'])
+            syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase actor={actor} op={op}')
+            return {'ok': True}
         if op == 'status':
             sites = [dict(r) for r in db.execute('SELECT * FROM sites WHERE owner=? ORDER BY name', (actor,))]
```

```diff
--- a/ops/broker.py
+++ b/ops/broker.py
@@
-PUBLIC_ERRORS = {'retry first mailbox in Webmail','mail DNS conflict','mail DNS publication pending','invalid mailbox name','use 16 to 128 visible ASCII characters','mailbox already exists','mailbox limit reached','mail is disabled','host session revocation pending', 'parent DS absent or removed must be confirmed', 'unknown operation', 'invalid arguments', 'admin required', 'invalid ticket', 'sign in again',
+PUBLIC_ERRORS = {'unsupported record type','invalid record name','invalid record content','unknown record','DNS record limit reached','hosting records are managed automatically','mail records are managed automatically','a CNAME cannot be the zone apex','a CNAME must be the only record at its name','DNS publication pending','retry first mailbox in Webmail','mail DNS conflict','mail DNS publication pending','invalid mailbox name','use 16 to 128 visible ASCII characters','mailbox already exists','mailbox limit reached','mail is disabled','host session revocation pending', 'parent DS absent or removed must be confirmed', 'unknown operation', 'invalid arguments', 'admin required', 'invalid ticket', 'sign in again',
                  'activate DNS first', 'delegation pending at parent', 'not your site', '20-site limit',
```

**Verify:** `PYTHONPATH=ops python3 -m unittest ops.test_dns_rpc ops.test_broker -v` → `OK`.

```bash
git add -- ops/broker.py ops/test_dns_rpc.py && git commit -m "feat(broker): authorize owner DNS record RPCs under the per-zone lock"
```

---

## Task 6 — Allowlist the transport shapes

**Files:** `server/panel.js` (edit), `server/panel.test.js` (append).

**RED.** Append to `server/panel.test.js`:

```js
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
```

Run `node --test server/panel.test.js` → expect 11 pass, 1 fail (`400 !== 200` on the dns-list call).

**GREEN.** Edit `server/panel.js` (apply these diffs):

```diff
--- a/server/panel.js
+++ b/server/panel.js
@@
 const fields = {
   'mail-list': ['id'], 'mail-create': ['id','local','password'],
+  'dns-list': ['id'], 'dns-add': ['id','name','type','content'], 'dns-remove': ['id','record'],
   login: ['ticket'], logout: [], status: [], create: ['name', 'key'],
```

```diff
--- a/server/panel.js
+++ b/server/panel.js
@@
       if (op === 'mail-list') {
         const {enabled,url,boxes}=result;
         if (typeof enabled!=='boolean' || !Array.isArray(boxes) || boxes.length>25 ||
             (enabled ? typeof url!=='string' || !/^https:\/\/webmail\.[a-z0-9.-]+\/$/.test(url) : url!==null)) throw new Error('invalid mail inventory');
         return {enabled,url,boxes:boxes.map(({address,state})=>{
           if (typeof address!=='string' || !['ready','pending'].includes(state)) throw new Error('invalid mailbox');
           return {address,state};
         })};
       }
+      if (op === 'dns-list') {
+        const {records}=result;
+        if (!Array.isArray(records) || records.length>100) throw new Error('invalid dns records');
+        return {records:records.map(({id,name,type,content,ttl})=>{
+          if (typeof id!=='string' || typeof name!=='string' || typeof type!=='string' ||
+              typeof content!=='string' || !Number.isInteger(ttl)) throw new Error('invalid dns record');
+          return {id,name,type,content,ttl};
+        })};
+      }
       if (op === 'status') {
```

**Verify:** `node --test server/panel.test.js` → 12 pass.

```bash
git add -- server/panel.js server/panel.test.js && git commit -m "feat(api): expose owner DNS record listing, add and remove"
```

---

## Task 7 — The record table and add form

**Files:** `src/app/dns-records.ts` (new), `src/app/dns-records.html` (new), `src/app/dns-records.spec.ts` (new).

**RED.** Create `src/app/dns-records.spec.ts`:

```typescript
import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DnsRecords } from './dns-records';

it('lists its own site records and adds only name, type and content', () => {
  TestBed.configureTestingModule({imports:[DnsRecords],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(DnsRecords); const h=TestBed.inject(HttpTestingController);
  f.componentRef.setInput('site',{id:'s1',name:'mine.test'}); f.detectChanges();
  const list=h.expectOne('/api/panel'); expect(list.request.body).toEqual({op:'dns-list',args:{id:'s1'}});
  list.flush({records:[{id:'7',name:'www',type:'A',content:'192.0.2.7',ttl:300}]}); f.detectChanges();
  const el:HTMLElement=f.nativeElement; expect(el.textContent).toContain('www');
  el.querySelector<HTMLInputElement>('[name=recordName]')!.value='blog';
  el.querySelector<HTMLSelectElement>('[name="type"]')!.value='CNAME';
  el.querySelector<HTMLInputElement>('[name=content]')!.value='target.mine.test';
  el.querySelector('form')!.dispatchEvent(new Event('submit',{cancelable:true}));
  const create=h.expectOne('/api/panel');
  expect(create.request.body).toEqual({op:'dns-add',args:{id:'s1',name:'blog',type:'CNAME',content:'target.mine.test'}});
  expect(create.request.headers.get('X-ODB-Panel')).toBe('1'); create.flush({ok:true});
  h.expectOne('/api/panel').flush({records:[{id:'8',name:'blog',type:'CNAME',content:'target.mine.test.',ttl:300}]}); f.detectChanges();
  expect(el.textContent).toContain('target.mine.test.');
  h.verify();
});

it('deletes a record by its id', () => {
  TestBed.configureTestingModule({imports:[DnsRecords],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(DnsRecords); const h=TestBed.inject(HttpTestingController);
  f.componentRef.setInput('site',{id:'s1',name:'mine.test'}); f.detectChanges();
  h.expectOne('/api/panel').flush({records:[{id:'7',name:'www',type:'A',content:'192.0.2.7',ttl:300}]}); f.detectChanges();
  const el:HTMLElement=f.nativeElement;
  el.querySelector<HTMLButtonElement>('button[aria-label="Delete A record www"]')!.click();
  const remove=h.expectOne('/api/panel');
  expect(remove.request.body).toEqual({op:'dns-remove',args:{id:'s1',record:'7'}});
  remove.flush({ok:true}); h.expectOne('/api/panel').flush({records:[]}); f.detectChanges();
  expect(el.textContent).toContain('No custom DNS records');
  h.verify();
});
```

Run `npm test -- --watch=false --include=src/app/dns-records.spec.ts` → expect `Failed to resolve import "./dns-records"`.

**GREEN.** Create `src/app/dns-records.ts`:

```typescript
import { Component, DestroyRef, EventEmitter, Input, OnChanges, Output, inject, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { PREVIEW_MODE } from './preview-mode';

export interface DnsRecord { id: string; name: string; type: string; content: string; ttl: number }

@Component({
  selector: 'odb-dns-records', templateUrl: './dns-records.html',
  styles: `
    h3 { margin-top:1.4rem; }
    table { width:100%; border-collapse:collapse; font-size:.86rem; margin:.6rem 0; }
    th,td { text-align:left; padding:.45rem .5rem; border-bottom:1px solid var(--line); overflow-wrap:anywhere; }
    th { color:var(--muted); font:600 .69rem/1.5 var(--mono); text-transform:uppercase; letter-spacing:.075em; }
    form { display:grid; gap:.5rem; max-width:35rem; margin-top:1rem; }
    label { display:grid; gap:.3rem; font-weight:550; }
    select,input { color:var(--text); background:var(--input); border:1px solid var(--line); padding:.55rem; border-radius:.4rem; }
    .types { display:grid; grid-template-columns:6rem minmax(0,1fr); gap:.5rem; }
  `,
})
export class DnsRecords implements OnChanges {
  @Input({required:true}) site!: { id: string; name: string };
  @Output() expired = new EventEmitter<HttpErrorResponse>();
  readonly preview = inject(PREVIEW_MODE);
  readonly types = ['A','AAAA','CNAME','TXT','MX','SRV','CAA'];
  private readonly http = inject(HttpClient);
  private readonly destroy = inject(DestroyRef);
  readonly records = signal<DnsRecord[]>([]);
  readonly busy = signal(false);
  readonly message = signal('');
  private revision = 0;

  ngOnChanges() { if (this.site?.id) this.load(); }

  private post<T>(op: string, args: Record<string, string>) {
    return this.http.post<T>('/api/panel', { op, args }, { headers: { 'X-ODB-Panel': '1' } })
      .pipe(takeUntilDestroyed(this.destroy));
  }
  private failed(error: HttpErrorResponse, revision: number) {
    if (revision !== this.revision) return;
    this.busy.set(false);
    if (error.status === 401 || (error.status === 403 && error.error?.error === 'sign in again')) {
      this.expired.emit(error); return;
    }
    this.message.set((typeof error.error?.error === 'string' ? error.error.error : 'DNS service unavailable')
      + '. Refresh the record list before retrying.');
  }
  load(notice = '') {
    const revision = ++this.revision; this.message.set(notice); this.busy.set(true);
    this.post<{records:DnsRecord[]}>('dns-list', { id: this.site.id }).subscribe({
      next: r => { if (revision === this.revision) { this.records.set(r.records); this.busy.set(false); } },
      error: e => this.failed(e, revision),
    });
  }
  add(name: string, type: string, content: string, form: HTMLFormElement) {
    if (this.busy()) return;
    const revision = ++this.revision; this.busy.set(true); this.message.set('Publishing DNS record…');
    this.post<{ok:boolean}>('dns-add', { id: this.site.id, name: name.trim(), type, content: content.trim() }).subscribe({
      next: () => { form.reset(); if (revision === this.revision) this.load('DNS record published.'); },
      error: e => this.failed(e, revision),
    });
  }
  remove(record: DnsRecord) {
    if (this.busy()) return;
    const revision = ++this.revision; this.busy.set(true); this.message.set('Removing DNS record…');
    this.post<{ok:boolean}>('dns-remove', { id: this.site.id, record: record.id }).subscribe({
      next: () => { if (revision === this.revision) this.load('DNS record removed.'); },
      error: e => this.failed(e, revision),
    });
  }
}
```

Create `src/app/dns-records.html`:

```html
<h3>DNS records</h3>
@if (preview) { <p>Preview only. No DNS server is connected.</p> }
<button type="button" [disabled]="busy()" (click)="load()">Refresh records</button>
<p role="status">{{ message() || (busy() ? 'Working…' : '') }}</p>
<table>
  <thead><tr><th>Type</th><th>Name</th><th>Content</th><th>TTL</th><th>Actions</th></tr></thead>
  <tbody>
  @for (record of records(); track record.id) {
    <tr>
      <td><code>{{ record.type }}</code></td><td><code>{{ record.name }}</code></td>
      <td><code>{{ record.content }}</code></td><td>{{ record.ttl }}</td>
      <td><button type="button" [disabled]="busy()" [attr.aria-label]="'Delete ' + record.type + ' record ' + record.name" (click)="remove(record)">Delete</button></td>
    </tr>
  } @empty { <tr><td colspan="5">No custom DNS records on this domain yet.</td></tr> }
  </tbody>
</table>
<form (submit)="$event.preventDefault(); add(name.value, type.value, content.value, form)">
  <div class="types">
    <label>Type <select #type name="type">@for (t of types; track t) { <option [value]="t">{{ t }}</option> }</select></label>
    <label>Name <input #name name="recordName" required maxlength="200" autocapitalize="none" spellcheck="false" placeholder="www, or @ for the domain root"></label>
  </div>
  <label>Content <input #content name="content" required maxlength="1024" autocapitalize="none" spellcheck="false" placeholder="192.0.2.7, target.example.com, 10 mail.example.com, or &quot;text&quot;"></label>
  <p>Records are published to your nameservers and verified before they are saved. The hosting A, NS, SOA and mail records are managed automatically and cannot be changed here.</p>
  <button class="primary" [disabled]="busy()">Add DNS record</button>
</form>
```

**Verify:** `npm test -- --watch=false --include=src/app/dns-records.spec.ts` → 2 pass.

```bash
git add -- src/app/dns-records.ts src/app/dns-records.html src/app/dns-records.spec.ts && git commit -m "feat(ui): add a DNS record table and form for a domain's tool page"
```

---

## Task 8 — Mount it inside DNS settings

**Files:** `src/app/domain-tool-page.ts` (edit), `src/app/domain-tool-page.html` (edit), `src/app/panel.html` (edit), `src/app/panel.spec.ts` (append).

**RED.** Append to `src/app/panel.spec.ts` (inside the existing `describe`):

```typescript
it('shows owner DNS records only for a live domain', () => {
  status({ ...tenant, sites: [{ ...site, live: 1 }] });
  openPage('domains');
  follow('/domain/one.test/dns');
  request('dns-list', { id: site.id }).flush({ records: [{ id: '1', name: 'www', type: 'A', content: '192.0.2.7', ttl: 300 }] });
  fixture.detectChanges();
  expect(el.querySelector('odb-dns-records')).not.toBeNull();
  expect(el.textContent).toContain('www');
  expect([...el.querySelectorAll('.nameservers code')].map(n => n.textContent)).toEqual(site.ns);
});
```

Run `npm test -- --watch=false --include=src/app/panel.spec.ts` → expect a failing expectation (`http.expectOne` finds no `dns-list` request).

**GREEN.** Edit `src/app/domain-tool-page.ts` (apply this diff):

```diff
--- a/src/app/domain-tool-page.ts
+++ b/src/app/domain-tool-page.ts
@@
-import { Component, computed, inject, input, output } from '@angular/core';
+import { HttpErrorResponse } from '@angular/common/http';
+import { Component, computed, inject, input, output } from '@angular/core';
 import { DeployRequest, GitDeploy } from './git-deploy';
+import { DnsRecords } from './dns-records';
@@
-  selector: 'odb-domain-tool-page', imports: [GitDeploy], templateUrl: './domain-tool-page.html',
+  selector: 'odb-domain-tool-page', imports: [GitDeploy, DnsRecords], templateUrl: './domain-tool-page.html',
@@
   readonly verify = output<Site>();
   readonly publish = output<DeployRequest>();
+  readonly expired = output<HttpErrorResponse>();
```

Edit `src/app/domain-tool-page.html` (apply this diff):

```diff
--- a/src/app/domain-tool-page.html
+++ b/src/app/domain-tool-page.html
@@
     <ol class="nameservers">@for (ns of site.ns; track ns) { <li><code>{{ ns }}</code></li> }</ol>
     @if (!site.live) { <button type="button" (click)="verify.emit(site)">Check delegation</button> }
+    @else { <odb-dns-records [site]="site" (expired)="expired.emit($event)" /> }
   }
```

Edit `src/app/panel.html` (apply this diff):

```diff
--- a/src/app/panel.html
+++ b/src/app/panel.html
@@
-          <odb-domain-tool-page [account]="s" [route]="route" [search]="search" (verify)="activate($event)" (publish)="deploy($event)" />
+          <odb-domain-tool-page [account]="s" [route]="route" [search]="search" (verify)="activate($event)" (publish)="deploy($event)" (expired)="failure($event)" />
```

**Verify:** `npm test -- --watch=false --include=src/app/panel.spec.ts` → all pass (the new test plus the existing suite, including "renders its claim-specific nameservers" and "resolves a direct tool URL ... fails closed").

```bash
git add -- src/app/domain-tool-page.ts src/app/domain-tool-page.html src/app/panel.html src/app/panel.spec.ts && git commit -m "feat(navigation): render DNS record management under DNS settings"
```

---

## Task 9 — Simulate records in the offline preview

**Files:** `src/preview/backend.ts` (edit), `src/preview/backend.spec.ts` (append).

**RED.** Append to `src/preview/backend.spec.ts`:

```typescript
it('simulates owner DNS records only on a live preview domain', async () => {
  const post = mount('?view=user');
  const s = await post<Snapshot>('status');
  const id = s.sites.find(x => x.live)!.id;
  await expect(post('dns-list', { id: 'foreign' })).rejects.toMatchObject({status:403});
  const before = await post<{records:{id:string;name:string}[]}>('dns-list', { id });
  await post('dns-add', { id, name: 'www', type: 'A', content: '192.0.2.7' });
  await expect(post('dns-add', { id, name: '@', type: 'CNAME', content: 'target.test' })).rejects.toMatchObject({status:400});
  const after = await post<{records:{id:string;name:string}[]}>('dns-list', { id });
  expect(before.records).toHaveLength(0);
  expect(after.records).toEqual([{id:'1',name:'www',type:'A',content:'192.0.2.7',ttl:300}]);
  await post('dns-remove', { id, record: after.records[0].id });
  expect((await post<{records:unknown[]}>('dns-list', { id })).records).toEqual([]);
});
```

Run `npm test -- --watch=false --include=src/preview/backend.spec.ts` → expect the new test to fail (unsupported operation → 400/503 mismatch).

**GREEN.** Edit `src/preview/backend.ts` (it is two separate edits to the same file — apply them in order).

Edit 1 — add the in-memory store next to the existing mailbox map:

```diff
--- a/src/preview/backend.ts
+++ b/src/preview/backend.ts
@@
   private readonly boxes=new Map<string,{address:string;state:'ready'}[]>();
+  private readonly records=new Map<string,{id:string;name:string;type:string;content:string;ttl:number}[]>();
+  private nextRecord=1;
```

Edit 2 — add the three operations immediately after the `mail-list`/`mail-create` block (the new block ends with `return ok();` and a closing brace, followed by the existing `if (op === 'add') {` line):

```diff
--- a/src/preview/backend.ts
+++ b/src/preview/backend.ts
@@
       this.boxes.set(s.id,[...boxes,{address,state:'ready'}]);return ok();
     }
+    if(op==='dns-list'||op==='dns-add'||op==='dns-remove'){
+      const s=this.data.sites.find(v=>v.id===args['id']); if(!s)return fail('not your site',403);
+      const records=this.records.get(s.id)??[];
+      if(op==='dns-list')return of(new HttpResponse({body:{records:structuredClone(records)}}));
+      if(!s.live)return fail('activate DNS first');
+      if(op==='dns-add'){
+        const type=args['type']??''; const name=(args['name']??'').trim().toLowerCase(); const value=(args['content']??'').trim();
+        if(!['A','AAAA','CNAME','TXT','MX','SRV','CAA'].includes(type))return fail('unsupported record type');
+        if(type==='CNAME'&&(name===''||name==='@'))return fail('a CNAME cannot be the zone apex');
+        if(name.length>200||value.length===0||value.length>1024)return fail('invalid record content');
+        if(records.length>=100)return fail('DNS record limit reached');
+        this.records.set(s.id,[...records,{id:String(this.nextRecord++),name:name||'@',type,content:value,ttl:300}]);
+        return ok();
+      }
+      if(!records.some(r=>r.id===args['record']))return fail('unknown record');
+      this.records.set(s.id,records.filter(r=>r.id!==args['record'])); return ok();
+    }
     if (op === 'add') {
```

**Verify:** `npm test -- --watch=false --include=src/preview/backend.spec.ts` → 5 pass.

```bash
git add -- src/preview/backend.ts src/preview/backend.spec.ts && git commit -m "feat(preview): simulate owner DNS records in memory"
```

---

## Task 10 — Install the module and document the feature

**Files:** `docs/ubuntu.md` (edit, two lines), `README.md` (edit, two places).

**RED.** Confirm the current text is absent:

```bash
grep -Fq 'dnsrecords' docs/ubuntu.md; echo "ubuntu: $?"
grep -Fq 'Add DNS record' README.md; echo "README: $?"
```

Expected: `ubuntu: 1` and `README: 1` (not found).

**GREEN.**

Edit `docs/ubuntu.md` line 77 so the new module is installed (add `dnsrecords` alphabetically):

```diff
--- a/docs/ubuntu.md
+++ b/docs/ubuntu.md
@@
-install -m 0644 ops/{access,accounts,core,dnsops,deploy}.py /opt/opendevbase/ops/
+install -m 0644 ops/{access,accounts,core,dnsops,dnsrecords,deploy}.py /opt/opendevbase/ops/
```

Edit the paragraph at `docs/ubuntu.md` that ends `... v1 generates apex A, NS and SOA only before an owner provisions a mailbox.` so it reads (append one sentence):

```diff
--- a/docs/ubuntu.md
+++ b/docs/ubuntu.md
@@
-restrict v1 to direct children of those suffixes (e.g. `example.co.uk` under `co.uk`). Keep the list current. Choose out-of-bailiwick nameservers. Do not take on a zone with a stale DS, existing mail/MX or other records unless the operator has planned a migration: v1 generates apex A, NS and SOA only before an owner provisions a mailbox.
+restrict v1 to direct children of those suffixes (e.g. `example.co.uk` under `co.uk`). Keep the list current. Choose out-of-bailiwick nameservers. Do not take on a zone with a stale DS, existing mail/MX or other records unless the operator has planned a migration: v1 generates apex A, NS and SOA only before an owner provisions a mailbox. Once a domain is delegated and shows **DNS active**, its owner can open **DNS settings → DNS records** and add A, AAAA, CNAME, TXT, MX, SRV or CAA records; the apex A, NS, SOA and any mail records stay managed by OpenDevBase and are re-verified before each change.
```

Edit `README.md` line 22 (the paragraph beginning "On the **Domains** page"):

```diff
--- a/README.md
+++ b/README.md
@@
-On the **Domains** page, each domain name expands or collapses its own tools. Multiple rows can stay open, including when you return from a tool page. **DNS settings** shows that domain’s nameservers and delegation check; **Git deployment** publishes to that domain after DNS activation. **Files** shows the checkout location and access instructions, and **Node.js** shows the runtime settings and published release. Adding a domain opens its DNS settings automatically.
+On the **Domains** page, each domain name expands or collapses its own tools. Multiple rows can stay open, including when you return from a tool page. **DNS settings** shows that domain’s nameservers and delegation check and, once the domain is live, a DNS record table where you can **Add DNS record** (A, AAAA, CNAME, TXT, MX, SRV or CAA) and delete your own records — the hosting A, NS, SOA and mail records are managed automatically. **Git deployment** publishes to that domain after DNS activation. **Files** shows the checkout location and access instructions, and **Node.js** shows the runtime settings and published release. Adding a domain opens its DNS settings automatically.
```

**Verify:**

```bash
grep -Fq 'dnsrecords' docs/ubuntu.md && grep -Fq 'Add DNS record' README.md && git diff --check && echo 'docs OK'
```

Expected: `docs OK`.

```bash
git add -- docs/ubuntu.md README.md && git commit -m "docs(dns): document owner-managed DNS records and install the module"
```

---

## Tests / validation

Run each independently from the repo root; do not let an early failure hide another suite.

```bash
# Ubuntu lab (needs python3-dnspython, python3-cryptography, argon2)
PYTHONPATH=ops python3 -m unittest discover -s ops -p 'test_*.py' -v
# this host
node --test server/panel.test.js
npm test -- --watch=false
npm run build
npm run ng -- build --configuration preview
```

Expected: the existing suites stay green; the four new `ops.test_dns_*`/`ops.test_dns_mail` modules pass (`OK`) and the modified `ops.test_mail_*` modules still pass; `node --test server/panel.test.js` reports 12 pass; `npm test` adds the 3 new Angular/vitest cases; `npm run build` and the preview build succeed.

Manual smoke in preview (no backend, no DNS):

```bash
npm run preview
```

Open `http://127.0.0.1:4300/domain/northstar-studio.test/dns` (that sample domain is live) and: the nameservers still render, the table is empty, **Add DNS record** with `A`/`www`/`192.0.2.7` appears in the table, **Delete** removes it, and reloading resets the list. Change the URL to `/domain/meadow-catalog.test/dns` (pending) and confirm only the nameservers plus **Check delegation** render.

Real-authority acceptance (Ubuntu lab only, on an owned test domain): after a real add, `dig @NS1_IP www.DOMAIN A +norecurse +comments +answer` and the same against `NS2_IP` must both return the new `A` with the `aa` flag, and the apex `SOA` serial must be unchanged. A DNS API outage mid-add must surface an error, write no DB row, and a retry must succeed exactly once (no duplicate RRset). Then create a mailbox on that same domain and confirm it still provisions while your custom record remains in both authorities.

## Risks, tradeoffs and open questions

- **Residual crash window.** `add`/`remove` write DNS first and the row second. A crash between them leaves the zone ahead of the DB; the next retry recomputes `before`/`after` from stored rows and `converge` accepts a zone already at `after`, so it self-heals — but the window exists. The alternative (row first, DNS second) trades it for a row that claims a record the zone does not serve.
- **Mail interaction is now shared state.** With Task 4, mail and owner records coexist, and `ops/maildns.py:reconcile` no longer conflicts on owner rows. A domain migrating *to* third-party mail while the platform publishes SPF/DKIM/DMARC is still out of scope (the pre-existing migration warning applies), and apex `MX`/`_dmarc`/DKIM stay immutable while mail is enabled.
- **Fixed TTL 300 and no edit-in-place** (edit = delete + add). Per-record TTL and a proper edit form are deliberate follow-ups; the DB column already supports TTL.
- **Apex/NS/SOA/apex-A are not owner-editable**, so this is "Cloudflare-like", not "Cloudflare-complete": an owner cannot repoint the hosting record or take over the zone, and wildcard records are allowed only as the leftmost label.
- **Locking.** Zone mutations take the existing per-zone flock in the broker (Task 5). `dns-list` intentionally does not take it (read-only).
- **PowerDNS specifics.** `converge` relies on `PATCH .../zones/<zone>` RRset `REPLACE`/`DELETE` semantics and on both endpoints being `kind: 'Native'` with no DNSSEC; any other zone shape fails closed with `DNS conflict: operator review required`. `MX`/`SRV` priority is typed inside the content string, not as a separate field, which keeps the transport contract at four fields.
- **Open question:** should `MAX_RECORDS` (100) and `TYPES` be operator-configurable in `/etc/opendevbase/config.json`? v1 hard-codes them; both are single constants if a deployment needs a different ceiling.

## Deviations found while implementing this plan

Each item below is a place where the plan as written did not work and was corrected in the code or the test. All 10 tasks were implemented, every RED was observed before its GREEN, and every commit is present.

1. **`content()` must canonicalise names absolutely** (`ops/dnsrecords.py`). `dns.rdata.from_text('IN', kind, value)` keeps MX/CNAME/SRV targets *relative* (`10 mail.shop.test`, no trailing dot) and splits a quoted TXT on spaces (`'"hello world"'` → `"hello" "world"`). Fixed by passing `origin=dns.name.root, relativize=False`. The plan's expected strings were right; the first implementation was wrong.
2. **Wildcard rule** (`ops/dnsrecords.py: fqdn`). The plan's condition (`any(label == '*' for label in labels[:-1])`) accepted `sub.*.shop.test`. Correct rule: `*` is valid only as the sole label (`*.shop.test`); anything else containing `*` is rejected.
3. **`ops/test_dns_records.py` storage test** used a bare `INSERT` twice with a "UNIQUE: ignored" comment; it must be `INSERT OR IGNORE` (production code already used it).
4. **`ops/test_dns_rpc.py` setUp** inserted the user without `with db:`, leaving an implicit transaction open, so `core.reserve()` raised `cannot start a transaction within a transaction`. Wrapped in `with db:` (as `ops/test_mail_rpc.py` already does).
5. **`src/app/dns-records.html`** needed `#form` on the `<form>` for `add(name.value, type.value, content.value, form)` to compile.
6. **Shared-contract change in `src/app/panel.spec.ts`.** `Panel.addDomain` pushes `/domain/<name>/dns` after a successful add, so the existing "registers a domain…" test ends on a *live* DNS page; it now must flush the extra `dns-list` request or `afterEach(http.verify())` fails.
7. **`ops/mailops.py: recheck`** (added beyond the plan). Its "intent with no staged mailbox" branch called `provision()`, which only accepts an exact base zone and would have failed with `DNS conflict` on a domain that has owner records. It now converges `base + owner rows` when rows exist and still calls `provision()` (asserted by `ops/test_mail_recheck.py`) when there are none.
8. **Renamed the mail-profile wrapper to `mail_profile`** to avoid shadowing the `profile` parameter of `zone(site, cfg, rows, profile=None)`.

Verified after implementation (all on this machine): `PYTHONPATH=ops python3 -m unittest discover -s ops` → 67 tests `OK`; `node --test server/panel.test.js` → 11 pass; `npm test -- --watch=false` → 32 pass; `npm run build` and `npm run ng -- build --configuration preview` both succeed; and an 11-check Playwright smoke test against `npm run preview` (run with `--port 4301`, since 4300 was occupied) confirmed add/delete/rejection/pending-domain behaviour in a real browser.

