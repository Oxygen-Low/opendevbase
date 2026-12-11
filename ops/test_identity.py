import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        self.assertEqual(core.role(db, 'root'), 'admin')
        with self.assertRaises(PermissionError): core.role(db, 'nobody')
