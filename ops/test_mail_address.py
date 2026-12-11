import unittest
from mailstore import address, secret_hash
from argon2 import PasswordHasher

class Input(unittest.TestCase):
    def test_address_is_derived_not_submitted_as_a_domain(self):
        self.assertEqual(address('Ada.Notes','example.test'),'ada.notes@example.test')
        for v in ('alice@other.test','../x','a..b','.admin','x/notes','a\nb','*',''):
            with self.assertRaises(ValueError): address(v,'example.test')
    def test_dovecot_hash_not_plaintext(self):
        pw='test-only-long-passphrase!'
        h=secret_hash(pw)
        self.assertTrue(h.startswith('{ARGON2ID}$argon2id$'))
        self.assertTrue(PasswordHasher().verify(h.removeprefix('{ARGON2ID}'),pw))
        with self.assertRaises(ValueError): secret_hash('short')
