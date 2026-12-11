from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3, unittest
from mailstore import catalog, stage, finish, listing

class Catalog(unittest.TestCase):
    def test_retry_never_overwrites_an_active_login(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for d in ('routes','auth'):
                (root/d).mkdir(); sqlite3.connect(root/d/'db.sqlite').close()
            with catalog(root,init=True) as db:
                stage(db,'sid','a.test','me@a.test'); stage(db,'sid','a.test','me@a.test')
                self.assertEqual(listing(db,'sid'),[{'address':'me@a.test','state':'pending'}])
                self.assertIsNone(db.execute('SELECT password FROM auth.creds').fetchone()[0])
                finish(db,'sid','me@a.test','fixture-hash')
                with self.assertRaises(ValueError): stage(db,'sid','a.test','me@a.test')
                self.assertEqual(listing(db,'different'),[])
                self.assertEqual(db.execute('SELECT password FROM auth.creds').fetchone()[0],'fixture-hash')
