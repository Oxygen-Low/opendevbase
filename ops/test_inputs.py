import sqlite3, unittest
from ops import core

class Check(unittest.TestCase):
    def test_behavior(self):
        self.assertTrue(core.matches(['B.example.','a.example.'],['a.example','b.example']))
        self.assertFalse(core.matches(['a.example'],['a.example','b.example']))
        self.assertEqual(core.repo('https://github.com/org/site.git'),'https://github.com/org/site.git')
        for bad in ['file:///etc','https://***@localhost/a/b','https://github.com/a/../b','-c x']:
            with self.assertRaises(ValueError): core.repo(bad)
