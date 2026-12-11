"""Owner-managed DNS records merged onto a verified hosting zone.

The hosting base RRsets (SOA, NS and the apex A) and any mail RRsets stay under
broker control; owner rows are stored locally and converged onto both authorities.
"""
import ipaddress
import re

import dns.exception
import dns.name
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
    if len(name) > 200 or (labels != ['*'] and not all(re.fullmatch(_LABEL, label) for label in labels)):
        raise ValueError('invalid record name')
    return name + '.' + zone + '.'


def content(kind, value):
    value = (value or '').strip()
    if kind == 'TXT':
        if len(value) > 255:
            raise ValueError('invalid record content')
        value = '"' + value.strip('"').replace('\\', '\\\\').replace('"', '\\"') + '"'
    try:
        # A zone-file style value: names are absolute (trailing dot), never relative to an origin.
        record = dns.rdata.from_text('IN', kind, value, origin=dns.name.root, relativize=False)
    except (dns.exception.DNSException, ValueError):
        raise ValueError('invalid record content')
    return record.to_text()


def stored(db, sid):
    return [dict(row) for row in db.execute(
        'SELECT id, name, type, content, ttl FROM dns_records WHERE site_id=? ORDER BY id', (sid,))]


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
    differing = changes(before, after)
    if todo and differing and before_write:
        before_write()
    for endpoint in todo:
        if differing:
            api(endpoint, '/' + fq, {'rrsets': differing}, method='PATCH')
    for endpoint in cfg['dns']:
        if state(endpoint) != want:
            raise ValueError('DNS publication pending')
