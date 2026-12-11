import unittest
from maildns import records,signature
from dnsops import _rrsets
from core import servers

class Records(unittest.TestCase):
    def test_generate_required_records_without_lowercasing_dkim(self):
        s={'id':'abc','name':'shop.test'}; c={'suffix':'edge.test','origin':'192.0.2.20'}
        p={'mx':'mx.edge.test','ip':'192.0.2.20','pub':'AbCd'*98}
        old=_rrsets('shop.test.',servers(s,c['suffix']),c['suffix'],c['origin'])
        new=records(s,old,p)
        self.assertEqual([r['type'] for r in new],['SOA','A','NS','MX','TXT','TXT','TXT'])
        self.assertIn('10 mx.edge.test.',str(new)); self.assertIn('v=spf1 ip4:192.0.2.20 -all',str(new))
        self.assertIn('_dmarc.shop.test.',str(new)); self.assertIn('odb1._domainkey.shop.test.',str(new))
        self.assertNotEqual(signature(new),signature(records(s,old,{**p,'pub':p['pub'].swapcase()})))
        self.assertIn(' 1 ',old[0]['records'][0]['content'])
