"""Prove delegation at the configured registries (never through a resolver)."""
import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request

import dns.flags
import dns.message
import dns.name
import dns.query
import dns.rcode
import dns.rdataclass
import dns.rdatatype
from core import matches, servers


def _endpoint(endpoint):
    url, key = endpoint
    u = urllib.parse.urlsplit(url)
    if (not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment
            or u.path not in ('', '/') or not key or u.scheme not in ('http', 'https')):
        raise ValueError('invalid DNS inventory')
    if u.scheme == 'http':  # cleartext only on loopback or the operator's private link
        addr = ipaddress.IPv4Address(u.hostname)
        if not any(addr in ipaddress.ip_network(r) for r in ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
            raise ValueError('invalid DNS inventory')
    return u.hostname.lower(), u.port or (443 if u.scheme == 'https' else 80)


def _query(name, kind):
    q = dns.message.make_query(name, kind)
    q.flags &= ~dns.flags.RD
    return q


def _values(section, q):
    question, = q.question
    return [v.to_text() for rr in section if rr.name == question.name
            and rr.rdtype == question.rdtype and rr.rdclass == dns.rdataclass.IN for v in rr]


def _good(q, r):
    return (q.is_response(r) and r.rcode() == dns.rcode.NOERROR
            and not r.flags & (dns.flags.TC | dns.flags.RA))


def referral(site, cfg):
    name = site['name']
    want = servers(site, cfg['suffix'])
    parent = dns.name.from_text(name.split('.', 1)[1])
    parent_ips = [str(ipaddress.IPv4Address(ip)) for ip in cfg['parents'][name.split('.', 1)[1]]]
    ns_ips = [ipaddress.IPv4Address(ip) for ip in cfg['ns_ipv4']]
    if (not parent_ips or len(ns_ips) != 2 or len(set(ns_ips)) != 2 or len(cfg['dns']) != 2
            or len({_endpoint(ep) for ep in cfg['dns']}) != 2):
        raise ValueError('invalid DNS inventory')
    for host in parent_ips:
        q = _query(name, 'NS')
        r = dns.query.tcp(q, str(ipaddress.IPv4Address(host)), timeout=4)
        if (not _good(q, r) or r.flags & dns.flags.AA or r.answer
                or not matches(_values(r.authority, q), want)):
            raise ValueError('delegation pending at parent')
        ds = _query(name, 'DS')
        answer = dns.query.tcp(ds, host, timeout=4)
        if (not _good(ds, answer) or not answer.flags & dns.flags.AA or answer.answer
                or not any(rr.name == parent and rr.rdclass == dns.rdataclass.IN and rr.rdtype == dns.rdatatype.SOA
                           for rr in answer.authority)):
            raise ValueError('parent DS absent or removed must be confirmed')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api(endpoint, path, payload=None, *, method=None):
    _endpoint(endpoint)
    url, key = endpoint
    req = urllib.request.Request(url.rstrip('/') + '/api/v1/servers/localhost/zones' + path,
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json'}, method=method)
    req.add_unredirected_header('X-API-Key', key)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(req, timeout=6) as res:
        data = res.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError('DNS conflict: operator review required')
        return json.loads(data) if data else None


def _rrsets(fq, ns, suffix, ip):
    expected = {'SOA': [f'{ns[0]}. hostmaster.{suffix}. 1 3600 600 604800 300'],
                'A': [ip], 'NS': [s + '.' for s in ns]}
    return [{'name': fq, 'type': kind, 'ttl': 300,
             'records': [{'content': v, 'disabled': False} for v in values]} for kind, values in expected.items()]


def _verify_zone(zone, desired):
    # Do not adopt an existing signed, secondary, or otherwise non-v1 zone.
    def signature(rrsets):
        return sorted((rs['name'].lower(), rs['type'], rs['ttl'],
                       sorted((r['content'].lower(), r['disabled']) for r in rs['records'])) for rs in rrsets)
    try:
        ok = (zone['name'].lower() == desired['name'] and zone['kind'] == 'Native' and not zone.get('dnssec')
              and signature(zone['rrsets']) == signature(desired['rrsets']))
    except (KeyError, TypeError, AttributeError):
        ok = False
    if not ok:
        raise ValueError('DNS conflict: operator review required')


def provision(site, cfg):
    referral(site, cfg)
    fq = site['name'] + '.'
    rrsets = _rrsets(fq, servers(site, cfg['suffix']), cfg['suffix'], str(ipaddress.IPv4Address(cfg['origin'])))
    zone = {'name': fq, 'kind': 'Native', 'nameservers': [], 'soa_edit_api': '', 'rrsets': rrsets}
    missing = []
    for ep in cfg['dns']:
        try:
            current = api(ep, '/' + fq)
        except urllib.error.HTTPError as error:
            with error:
                if error.code != 404: raise
            missing.append(ep)
        else:
            _verify_zone(current, zone)
    for ep in missing:
        api(ep, '', zone)  # create only; never replace or delete existing records
    for ep in cfg['dns']:
        _verify_zone(api(ep, '/' + fq), zone)
    for host in cfg['ns_ipv4']:
        for send in (dns.query.tcp, dns.query.udp):
            for rr in rrsets:
                q = _query(fq, rr['type'])
                r = send(q, host, timeout=4)
                want = sorted(v['content'].lower() for v in rr['records'])
                actual = sorted(v.lower() for v in _values(r.answer, q))
                if not _good(q, r) or not r.flags & dns.flags.AA or len(r.answer) != 1 or actual != want:
                    raise ValueError('authoritative publication pending')
