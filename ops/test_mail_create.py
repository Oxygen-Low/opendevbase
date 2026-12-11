import sqlite3,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from core import connect,issue,reserve
from mailstore import catalog
from mailops import create_box,account_page

class Create(unittest.TestCase):
    def test_failure_keeps_pending_retryable_and_never_changes_ready_password(self):
        db=connect(':memory:'); self.addCleanup(db.close); root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for d in ('routes','auth','keys'): (root/d).mkdir()
        for d in ('routes','auth'): sqlite3.connect(root/d/'db.sqlite').close()
        with catalog(root,init=True): pass
        for u in ('odb-a','odb-b'): db.execute("INSERT INTO users VALUES(?,'user')",(u,))
        tok=issue(db,'odb-a','session',int(time.time())); bad=issue(db,'odb-b','session',int(time.time()))
        cfg={'mail_enabled':True,'suffix':'edge.test','origin':'192.0.2.20'}
        s=reserve(db,'odb-a','shop.test',['test'],cfg['suffix']); pw='local-fixture-passphrase!'
        def create(token): return create_box(db,cfg,root,token,s['id'],'help',pw,root)
        def failed(site,c,p,stage,*args,**kwargs): stage(); raise ValueError('mail DNS publication pending')
        with patch('dnsops.referral'),patch('mailops.recipient_ready'),patch('maildns.reconcile',side_effect=failed) as dns:
            with self.assertRaises(PermissionError): create(bad)
            with self.assertRaisesRegex(ValueError,'activate DNS'): create(tok)
            dns.assert_not_called(); self.assertEqual(list((root/'keys').iterdir()),[])
            with db: db.execute('UPDATE sites SET live=1 WHERE id=?',(s['id'],))
            with self.assertRaisesRegex(ValueError,'publication pending'): create(tok)
            self.assertEqual(account_page(db,cfg,'odb-a',s['id'],root)['boxes'][0]['state'],'pending')
            dns.side_effect=lambda s,c,p,stage,*args,**kwargs: stage()
            create(tok)
            with self.assertRaisesRegex(ValueError,'already exists'): create(tok)
            self.assertEqual(account_page(db,cfg,'odb-a',s['id'],root)['boxes'],[{'address':'help@shop.test','state':'ready'}])
