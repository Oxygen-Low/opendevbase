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