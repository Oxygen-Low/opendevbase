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
