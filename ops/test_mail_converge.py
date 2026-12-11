import copy, unittest
from unittest.mock import patch
from core import servers
from dnsops import _rrsets
from maildns import reconcile,records

class Converge(unittest.TestCase):
    def test_conflict_on_second_means_no_stage_or_write_and_retry_repairs_only_base(self):
        s={'id':'abc','name':'shop.test'}; c={'suffix':'edge.test','origin':'192.0.2.20','dns':['a','b'],'ns_ipv4':[]}
        p={'mx':'mx.edge.test','ip':c['origin'],'pub':'AbCd'}
        base=_rrsets('shop.test.',servers(s,c['suffix']),c['suffix'],c['origin']); final=records(s,base,p)
        zones={k:{'name':'shop.test.','kind':'Native','rrsets':copy.deepcopy(base)} for k in c['dns']}
        zones['b']['rrsets'][1]['records'][0]['content']='192.0.2.99'; events=[]
        def api(ep,path,payload=None,*,method=None):
            if method=='PATCH':
                self.assertEqual({r['type'] for r in payload['rrsets']},{'SOA','MX','TXT'})
                self.assertTrue(all(r['changetype']=='REPLACE' for r in payload['rrsets']))
                events.append(ep); zones[ep]['rrsets']=copy.deepcopy(final); return None
            return zones[ep]
        with patch('maildns.api',side_effect=api),patch('maildns.referral'),patch('maildns.wire_check') as wire:
            with self.assertRaisesRegex(ValueError,'DNS conflict'): reconcile(s,c,p,lambda:events.append('stage'))
            self.assertEqual(events,[])
            zones['b']['rrsets']=copy.deepcopy(final)
            reconcile(s,c,p,lambda:events.append('stage')); reconcile(s,c,p)
            self.assertEqual(events,['stage','a']); self.assertEqual(wire.call_count,2)
