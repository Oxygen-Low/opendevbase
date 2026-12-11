import unittest
from core import connect,reserve
from mailops import account_page

class Owner(unittest.TestCase):
    def test_admin_is_not_an_ownership_bypass(self):
        db=connect(':memory:'); self.addCleanup(db.close)
        s=reserve(db,'odb-a','shop.test',['test'],'edge.test')
        self.assertEqual(account_page(db,{},'odb-a',s['id']),{'enabled':False,'url':None,'boxes':[]})
        for wrong in ('root','odb-b'):
            with self.assertRaises(PermissionError): account_page(db,{},wrong,s['id'])
        self.assertEqual(db.execute('SELECT count(*) FROM mail_intents').fetchone()[0],0)
