import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        t = core.issue(db, 'root', 'ticket', 10)
        s = core.redeem(db, t, 11)
        self.assertEqual(core.principal(db, s, 12), 'root')
        for f in [lambda: core.redeem(db,t,12), lambda: core.principal(db,s,30000), lambda: core.principal(db,t,12)]:
            with self.assertRaises(PermissionError): f()
        self.assertNotIn(s, str([tuple(r) for r in db.execute('select * from tokens')]))
