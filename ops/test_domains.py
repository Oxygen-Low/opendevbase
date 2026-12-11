import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        db = core.connect(':memory:')
        a = core.reserve(db, 'odb-a', 'Example.COM', ['com'], 'edge.operator.com')
        b = core.reserve(db, 'odb-b', 'example.com', ['com'], 'edge.operator.com')
        self.assertNotEqual(a['id'], b['id'])
        self.assertEqual(core.reserve(db,'odb-a','example.com',['com'],'edge.operator.com')['id'],a['id'])
        self.assertEqual(len(core.servers(a,'edge.operator.com')),2)
        with self.assertRaises(ValueError): core.reserve(db,'odb-a','../../etc',['com'],'edge.operator.com')
        with self.assertRaises(ValueError): core.reserve(db,'odb-a','operator.com',['com'],'edge.operator.com')
