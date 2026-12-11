import tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from core import connect,issue,reserve
from broker import rpc,activate

class MailRpc(unittest.TestCase):
    def test_owner_is_always_session_derived(self):
        db=connect(':memory:'); self.addCleanup(db.close)
        with db: db.execute("INSERT INTO users VALUES('odb-a','user')")
        cfg={'suffix':'edge.test'}; s=reserve(db,'odb-a','shop.test',['test'],cfg['suffix'])
        root=issue(db,'root','session',int(time.time())); user=issue(db,'odb-a','session',int(time.time()))
        req={'op':'mail-list','args':{'id':s['id']},'token':user}
        self.assertEqual(rpc(db,cfg,req)['enabled'],False)
        with self.assertRaises(PermissionError): rpc(db,cfg,{**req,'token':root})
        with self.assertRaises(ValueError): rpc(db,cfg,{**req,'args':{**req['args'],'actor':'root'}})
        with self.assertRaises(PermissionError): rpc(db,cfg,{'op':'mail-create','token':root,'args':{'id':s['id'],'local':'me','password':'not-used'}})
    def test_reactivation_with_intent_never_calls_base_only_writer(self):
        db=connect(':memory:'); self.addCleanup(db.close)
        s=reserve(db,'odb-a','shop.test',['test'],'edge.test')
        with db: db.execute('INSERT INTO mail_intents VALUES(?,?,?,?)',(s['id'],'mx.edge.test','192.0.2.20','AbCd'))
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch('broker.STATE',folder),patch('dnsops.provision') as web,patch('mailops.recheck') as mail:
            activate(db,{'mail_enabled':True},'odb-a',s['id']); web.assert_not_called(); mail.assert_called_once()
