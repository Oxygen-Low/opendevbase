import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from broker import rpc
from core import connect, issue, reserve


class TlsRpc(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("INSERT INTO users VALUES('odb-a','user')")
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.hosts = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = {'suffix': 'edge.test', 'origin': '192.0.2.20', 'dns': ['a', 'b'],
                    'parents': {'test': ['192.0.2.1']}, 'ns_ipv4': [],
                    'caddy_storage': str(self.state)}
        self.site = reserve(self.db, 'odb-a', 'shop.test', ['test'], 'edge.test')
        now = int(time.time())
        self.user = issue(self.db, 'odb-a', 'session', now)
        self.root = issue(self.db, 'root', 'session', now)
        self.patch = patch('broker.STATE', self.state)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def call(self, op, token, **args):
        return rpc(self.db, self.cfg, {'op': op, 'token': token, 'args': args})

    def test_status_requires_an_owned_live_site(self):
        with self.assertRaises(PermissionError):
            self.call('tls-status', self.root, id=self.site['id'])
        with self.assertRaisesRegex(ValueError, 'activate DNS first'):
            self.call('tls-status', self.user, id=self.site['id'])
        with self.db:
            self.db.execute('UPDATE sites SET live=1 WHERE id=?', (self.site['id'],))
        self.assertEqual(self.call('tls-status', self.user, id=self.site['id']),
                         {'state': 'pending', 'issuer': None, 'expires': None, 'days': None})

    def test_secure_reproves_delegation_and_returns_a_status(self):
        with self.db:
            self.db.execute('UPDATE sites SET live=1, release=? WHERE id=?', ('r' * 32, self.site['id']))
        (self.hosts / 'shop.test.caddy').write_text('shop.test {\n}\n')
        with patch('tlsops.VHOSTS', self.hosts), patch('dnsops.referral') as referral, \
                patch('tlsops.reload_caddy') as reload:
            result = self.call('tls-secure', self.user, id=self.site['id'])
        referral.assert_called_once()
        reload.assert_called_once()
        self.assertEqual(result, {'state': 'pending', 'issuer': None, 'expires': None, 'days': None})

    def test_secure_refuses_a_live_domain_without_a_release(self):
        with self.db:
            self.db.execute('UPDATE sites SET live=1 WHERE id=?', (self.site['id'],))
        with self.assertRaisesRegex(ValueError, 'publish a release'):
            self.call('tls-secure', self.user, id=self.site['id'])

    def test_unknown_operation_and_fields_are_rejected(self):
        with self.assertRaises(ValueError):
            self.call('tls-status', self.user, id=self.site['id'], zone='other.test')
        with self.assertRaises(ValueError):
            self.call('tls-renew', self.user, id=self.site['id'])
