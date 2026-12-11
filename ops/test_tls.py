import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from core import connect, reserve
from tlsops import published, secure, status

SITE = {'id': 'a' * 32, 'name': 'shop.test', 'live': 1}
LETSENCRYPT = 'acme-v02.api.letsencrypt.org-directory'


def leaf(storage, name, days=90, sans=None, issuer="Let's Encrypt", ca=LETSENCRYPT):
    """Write a self-signed leaf exactly where Caddy would store a managed one."""
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder()
                   .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
                   .issuer_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, issuer),
                                           x509.NameAttribute(NameOID.COMMON_NAME, 'R11')]))
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=days))
                   .add_extension(x509.SubjectAlternativeName(
                       [x509.DNSName(entry) for entry in (sans or [name])]), critical=False)
                   .sign(key, hashes.SHA256()))
    path = Path(storage) / 'certificates' / ca / name / (name + '.crt')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return path


class Status(unittest.TestCase):
    def setUp(self):
        self.storage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = {'caddy_storage': str(self.storage)}

    def test_a_stored_certificate_is_reported_as_secured(self):
        leaf(self.storage, 'shop.test')
        result = status(SITE, self.cfg)
        self.assertEqual(result['state'], 'secured')
        self.assertEqual(result['issuer'], "Let's Encrypt")
        self.assertIsInstance(result['expires'], int)
        self.assertIn(result['days'], (89, 90))

    def test_no_certificate_is_pending_not_secured(self):
        self.assertEqual(status(SITE, self.cfg),
                         {'state': 'pending', 'issuer': None, 'expires': None, 'days': None})

    def test_an_expired_certificate_is_reported_as_expired(self):
        leaf(self.storage, 'shop.test', days=-1)
        result = status(SITE, self.cfg)
        self.assertEqual(result['state'], 'expired')
        self.assertLess(result['days'], 0)

    def test_a_certificate_for_another_name_is_never_adopted(self):
        leaf(self.storage, 'shop.test', sans=['other.test'])
        self.assertEqual(status(SITE, self.cfg)['state'], 'pending')

    def test_an_unparseable_certificate_is_never_adopted(self):
        path = Path(self.storage) / 'certificates' / LETSENCRYPT / 'shop.test' / 'shop.test.crt'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'not a certificate')
        self.assertEqual(status(SITE, self.cfg)['state'], 'pending')

    def test_the_newest_covering_certificate_wins_across_issuers(self):
        leaf(self.storage, 'shop.test', days=3)
        leaf(self.storage, 'shop.test', days=90, issuer='ZeroSSL',
             ca='acme-v02.api.zerossl.com-directory')
        result = status(SITE, self.cfg)
        self.assertEqual(result['issuer'], 'ZeroSSL')
        self.assertIn(result['days'], (89, 90))


class Published(unittest.TestCase):
    def test_a_domain_counts_as_published_only_when_caddy_has_its_vhost(self):
        hosts = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch('tlsops.VHOSTS', hosts):
            self.assertFalse(published(SITE, {}))
            (hosts / 'shop.test.caddy').write_text('shop.test {\n}\n')
            self.assertTrue(published(SITE, {}))


class Secure(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("INSERT INTO users VALUES('odb-a','user')")
        self.site = reserve(self.db, 'odb-a', 'shop.test', ['test'], 'edge.test')
        self.storage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        hosts = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.patch = patch('tlsops.VHOSTS', hosts)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.hosts = hosts
        self.cfg = {'caddy_storage': str(self.storage), 'suffix': 'edge.test', 'origin': '192.0.2.20',
                    'parents': {'test': ['192.0.2.1']}, 'dns': ['a', 'b'], 'ns_ipv4': []}

    def live(self, release='r' * 32):
        with self.db:
            self.db.execute('UPDATE sites SET live=1, release=? WHERE id=?', (release, self.site['id']))

    def test_root_is_not_an_ownership_bypass(self):
        with self.assertRaises(PermissionError):
            secure(self.db, 'root', self.site['id'], self.cfg)

    def test_a_pending_domain_cannot_request_a_certificate(self):
        with self.assertRaisesRegex(ValueError, 'activate DNS first'):
            secure(self.db, 'odb-a', self.site['id'], self.cfg)

    def test_a_live_domain_without_a_published_release_is_refused(self):
        self.live(release=None)
        with self.assertRaisesRegex(ValueError, 'publish a release'):
            secure(self.db, 'odb-a', self.site['id'], self.cfg)

    def test_secure_reproves_delegation_then_reloads_caddy(self):
        self.live()
        (self.hosts / 'shop.test.caddy').write_text('shop.test {\n}\n')
        with patch('dnsops.referral') as referral, patch('tlsops.reload_caddy') as reload:
            result = secure(self.db, 'odb-a', self.site['id'], self.cfg)
        referral.assert_called_once()
        reload.assert_called_once()
        # Issuance is asynchronous: a reload alone must never be reported as secured.
        self.assertEqual(result, {'state': 'pending', 'issuer': None, 'expires': None, 'days': None})

    def test_a_domain_that_no_longer_delegates_is_not_handed_to_the_ca(self):
        self.live()
        (self.hosts / 'shop.test.caddy').write_text('shop.test {\n}\n')
        with patch('dnsops.referral', side_effect=ValueError('delegation pending at parent')), \
                patch('tlsops.reload_caddy') as reload, self.assertRaisesRegex(ValueError, 'delegation pending'):
            secure(self.db, 'odb-a', self.site['id'], self.cfg)
        reload.assert_not_called()

