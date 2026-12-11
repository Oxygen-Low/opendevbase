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
            db.execute('INSERT OR IGNORE INTO dns_records(site_id,name,type,content,ttl) VALUES(?,?,?,?,?)',
                       (site['id'], 'www.shop.test.', 'A', '192.0.2.7', 300))
            db.execute('INSERT OR IGNORE INTO dns_records(site_id,name,type,content,ttl) VALUES(?,?,?,?,?)',
                       (site['id'], 'www.shop.test.', 'A', '192.0.2.7', 300))  # UNIQUE: ignored
        self.assertEqual([(r['name'], r['type'], r['ttl']) for r in stored(db, site['id'])],
                         [('www.shop.test.', 'A', 300)])
        self.assertEqual(stored(db, 'other-site'), [])
