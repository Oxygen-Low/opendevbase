import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        db.execute("insert into users values('odb-alice','user')")
        s = core.issue(db,'odb-alice','session',1)
        with self.assertRaises(PermissionError): core.change(db,'odb-alice','odb-alice','admin')
        with self.assertRaises(ValueError): core.change(db,'root','root','user')
        core.change(db,'root','odb-alice','admin')
        self.assertEqual(core.role(db,'odb-alice'),'admin')
        with self.assertRaises(PermissionError): core.principal(db,s,2)
