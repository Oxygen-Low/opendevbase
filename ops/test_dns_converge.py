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
