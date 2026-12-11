import unittest,base64
from accounts import keyline

from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from accounts import create
from core import connect

class Provisioning(unittest.TestCase):
    name = 'odb-alice'
    key = 'ssh-ed25519 ' + base64.b64encode(
        b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes(32)).decode()

    def setUp(self):
        self.keys = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('accounts.KEYS', self.keys))
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        self.lookup = self.enterContext(patch('accounts.pwd.getpwnam', side_effect=KeyError))
        self.command = self.enterContext(patch('accounts.subprocess.run'))

    def assert_db_name_unavailable(self, statement):
        with self.db:
            self.db.execute(statement, (self.name,))
        with self.assertRaises(ValueError):
            create(self.db, 'root', self.name, self.key)
        self.command.assert_not_called()
        self.assertFalse((self.keys / self.name).exists())

    def test_existing_key_or_broken_key_link_stops_before_useradd(self):
        path = self.keys / self.name
        for dangling in (False, True):
            with self.subTest(dangling=dangling):
                if dangling:
                    path.symlink_to(self.keys / 'does-not-exist')
                else:
                    path.write_text('previous public key')
                try:
                    with self.assertRaises(ValueError):
                        create(self.db, 'root', self.name, self.key)
                    self.command.assert_not_called()
                    if not dangling:
                        self.assertEqual(path.read_text(), 'previous public key')
                finally:
                    path.unlink()

    def test_root_and_service_names_reserved_even_when_absent_from_linux(self):
        for name in ('root', 'odb-panel', 'odb-buildroot'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                create(self.db, 'root', name, self.key)
        self.command.assert_not_called()

    def test_existing_linux_account_is_not_adopted(self):
        self.lookup.side_effect = None
        with self.assertRaises(ValueError):
            create(self.db, 'root', self.name, self.key)
        self.command.assert_not_called()
        self.assertFalse((self.keys / self.name).exists())

    def test_orphaned_admin_is_refused_before_useradd(self):
        self.assert_db_name_unavailable("INSERT INTO users VALUES(?,'admin')")

    def test_orphaned_ticket_prevents_name_reuse(self):
        self.assert_db_name_unavailable("INSERT INTO tokens VALUES('test-hash',?,'ticket',0)")

    def test_orphaned_site_prevents_name_reuse(self):
        self.assert_db_name_unavailable("INSERT INTO sites(id,name,owner) VALUES('s','a.example',?)")

    def test_interrupted_provisioning_blocks_name_reuse(self):
        self.command.side_effect = RuntimeError('quota or account tool unavailable')
        with self.assertRaises(RuntimeError): create(self.db, 'root', self.name, self.key)
        self.command.reset_mock()
        with self.assertRaises(ValueError): create(self.db, 'root', self.name, self.key)
        self.command.assert_not_called()


class Keys(unittest.TestCase):
    def test_new_account_starts_as_user_and_gets_quota_before_its_key(self):
        db = connect(':memory:')
        self.addCleanup(db.close)
        blob = bytes.fromhex('0000000b') + b'ssh-ed25519' + bytes.fromhex('00000020') + bytes(32)
        key = 'ssh-ed25519 ' + base64.b64encode(blob).decode()
        with TemporaryDirectory() as d, patch('accounts.KEYS', Path(d)), \
             patch('accounts.pwd.getpwnam', side_effect=[KeyError(), SimpleNamespace(pw_uid=1001, pw_gid=1001)]), patch('accounts.subprocess.run') as run:
            create(db,'root','odb-alice',key)
            self.assertEqual([c.args[0][0] for c in run.call_args_list], ['/usr/sbin/useradd','/usr/sbin/setquota'])
            self.assertEqual((Path(d)/'odb-alice').read_text(), key+'\n')
            self.assertEqual(db.execute('SELECT role FROM users WHERE name=?', ('odb-alice',)).fetchone()[0], 'user')
            from accounts import verify_os_identity
            verify_os_identity(db,'odb-alice',1001)
            with self.assertRaises(PermissionError): verify_os_identity(db,'odb-alice',1002)
            run.reset_mock()
            with self.assertRaises(PermissionError): create(db,'odb-alice','odb-bob',key)
            run.assert_not_called()

    def test_only_public_ed25519(self):
        blob=bytes.fromhex('0000000b')+b'ssh-ed25519'+bytes.fromhex('00000020')+bytes(32)
        key='ssh-ed25519 '+base64.b64encode(blob).decode()
        self.assertEqual(keyline(key),key+'\n')
        for v in [key+'\ncommand=x','ssh-rsa xxx','ssh-ed25519 AA==']:
            with self.assertRaises(ValueError): keyline(v)
