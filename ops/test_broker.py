import time
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from broker import rpc
from core import connect, issue


class RoleWorkflow(unittest.TestCase):
    def setUp(self):
        state_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch('broker.STATE', Path(state_dir)))
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("INSERT INTO users VALUES ('odb-alice','user')")
        self.root = self.login('root')
        self.user = self.login('odb-alice')

    def call(self, token, op, **args):
        return rpc(self.db, {'suffix':'edge.example'}, dict(op=op, token=token, args=args))

    def login(self, name):
        ticket = issue(self.db, name, 'ticket', int(time.time()))
        return self.call('', 'login', ticket=ticket)['session']

    def test_root_can_promote_and_demote_existing_account(self):
        self.assertEqual(self.call(self.user, 'status')['users'], [])
        self.call(self.root,'role',name='odb-alice',role='admin')
        with self.assertRaises(PermissionError): self.call(self.user,'status')
        promoted = self.login('odb-alice')
        self.assertEqual(self.call(promoted,'status')['role'], 'admin')
        with patch('broker.stop_host_sessions') as stop:
            self.call(self.root,'role',name='odb-alice',role='user')
            stop.assert_called_once_with('odb-alice')
        with self.assertRaises(PermissionError): self.call(promoted,'status')
        self.assertEqual(self.call(self.login('odb-alice'),'status')['role'], 'user')

    def test_neither_forged_actor_nor_user_can_grant_admin(self):
        with self.assertRaises(PermissionError):
            rpc(self.db,{},dict(token=self.user,op='role',actor='root',args={'name':'odb-alice','role':'admin'}))
        with self.assertRaises(ValueError): self.call(self.root,'role',name='root',role='user')

    def test_http_cannot_open_host_shell(self):
        with self.assertRaises(ValueError): self.call(self.root,'shell')
