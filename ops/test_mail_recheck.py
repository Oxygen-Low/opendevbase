import sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from core import connect,reserve
from mailops import recheck

class Recheck(unittest.TestCase):
    def test_intent_without_mailboxes_is_not_a_mail_zone(self):
        db=connect(':memory:'); self.addCleanup(db.close)
        s=reserve(db,'odb-a','shop.test',['test'],'edge.test')
        with db: db.execute('INSERT INTO mail_intents VALUES(?,?,?,?)',(s['id'],'mx.edge.test','192.0.2.20','AbCd'))
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for d in ('routes','auth','keys'): (root/d).mkdir()
        for d in ('routes','auth'): sqlite3.connect(root/d/'db.sqlite').close()
        from mailstore import catalog
        with catalog(root,init=True): pass
        cfg={'mail_enabled':True,'suffix':'edge.test','origin':'192.0.2.20'}
        with patch('dnsops.provision') as web, patch('mailops.recipient_ready') as ready:
            recheck(db,s,cfg,root)
            web.assert_called_once(); ready.assert_not_called()
