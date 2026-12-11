import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import broker
from core import connect, issue


class Revocation(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO users VALUES('odb-user','admin')")
        self.root = issue(self.db,'root','session',int(time.time()))
        self.old = issue(self.db,'odb-user','session',int(time.time()))
        store = tempfile.TemporaryDirectory(); self.addCleanup(store.cleanup)
        location = patch.object(broker,'STATE',Path(store.name)); location.start(); self.addCleanup(location.stop)

    def call(self, op, args=None, token=None):
        return broker.rpc(self.db, {'suffix':'edge.test'}, {'op':op,'token':token or self.root,'args':args or {}})

    def test_failed_host_stop_is_retryable_and_blocks_repromotion(self):
        target={'name':'odb-user','role':'user'}
        with patch('broker.stop_host_sessions',side_effect=RuntimeError('manager unavailable')):
            with self.assertRaises(RuntimeError): self.call('role',target)
        with self.assertRaises(PermissionError): self.call('status',token=self.old)
        pending=self.call('status')['users'][0]
        self.assertEqual((pending['role'],pending['revoking']),('user',1))
        with self.assertRaisesRegex(ValueError,'revocation pending'):
            self.call('role',dict(target,role='admin'))
        with patch('broker.stop_host_sessions') as stop:
            broker.reconcile(self.db)
            broker.reconcile(self.db)
            stop.assert_called_once_with('odb-user')
        self.assertEqual(self.call('status')['users'][0]['revoking'],0)
        self.call('role',dict(target,role='admin'))
        self.assertEqual(self.call('status')['users'][0]['role'],'admin')
