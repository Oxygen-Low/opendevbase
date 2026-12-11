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
        with self.db:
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