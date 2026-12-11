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
