import copy
import json
import threading
import unittest
import urllib.error
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import dns.flags
import dns.message
import dns.rrset


SITE = {'id': 'a' * 32, 'name': 'mine.test'}
CFG = {'suffix': 'edge.operator.test', 'parents': {'test': ['192.0.2.1', '192.0.2.2']},
       'ns_ipv4': ['192.0.2.3', '192.0.2.4'], 'origin': '192.0.2.5',
       'dns': [['http://10.8.0.1:8081', 'fixture-a'], ['http://10.8.0.2:8081', 'fixture-b']]}
NS = [SITE['id'] + '.' + x + '.' + CFG['suffix'] + '.' for x in 'ab']


class Referral(unittest.TestCase):
    def test_requires_exact_nonrecursive_referral_from_every_parent(self):
        from dnsops import referral
        for invalid in (None, 'answer', 'extra', 'missing', 'recursive', 'error'):
            seen = []
            def reply(q, host, timeout):
                self.assertFalse(q.flags & dns.flags.RD)
                r = dns.message.make_response(q)
                if q.question[0].rdtype == dns.rdatatype.DS:
                    r.flags |= dns.flags.AA
                    r.authority.append(dns.rrset.from_text('test.', 300, 'IN', 'SOA', 'ns.test. ops.test. 1 2 3 4 5'))
                    return r
                seen.append(host)
                case = invalid if host == CFG['parents']['test'][1] else None
                names = NS + ['other.test.'] if case == 'extra' else NS[:1] if case == 'missing' else NS
                rr = dns.rrset.from_text('MINE.test.', 300, 'IN', 'NS', *names)
                (r.answer if case == 'answer' else r.authority).append(rr)
                if case == 'recursive': r.flags |= dns.flags.RA
                if case == 'error': r.set_rcode(2)
                return r
            with self.subTest(invalid=invalid), patch('dnsops.dns.query.tcp', side_effect=reply):
                if invalid:
                    with self.assertRaisesRegex(ValueError, 'delegation pending'): referral(SITE, CFG)
                else: referral(SITE, CFG)
                self.assertEqual(seen, CFG['parents']['test'])

    def test_ds_must_be_authoritatively_absent(self):
        from dnsops import referral
        def reply(q, *args, **kwargs):
            r = dns.message.make_response(q)
            if q.question[0].rdtype == dns.rdatatype.NS:
                r.authority.append(dns.rrset.from_text('mine.test.', 300, 'IN', 'NS', *NS))
            return r  # referral alone cannot establish unsigned status
        with patch('dnsops.dns.query.tcp', side_effect=reply), self.assertRaisesRegex(ValueError, 'DS'):
            referral(SITE, CFG)

    def test_duplicate_infrastructure_is_rejected_before_io(self):
        from dnsops import referral
        for key in ['dns', 'ns_ipv4']:
            cfg = copy.deepcopy(CFG)
            cfg[key][1] = cfg[key][0]
            with self.subTest(key=key), patch('dnsops.dns.query.tcp') as send, self.assertRaises(ValueError):
                try: referral(SITE, cfg)
                finally: send.assert_not_called()


@contextmanager
def local_api():
    state = {'zone': None, 'writes': 0, 'redirect': False, 'followed': False}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *unused): pass
        def reply(self, code, data):
            self.send_response(code); self.end_headers(); self.wfile.write(json.dumps(data).encode())
        def do_GET(self):
            if self.path == '/moved': state['followed'] = True
            if self.path.endswith('/mine.test.') and state['redirect']:
                self.send_response(302); self.send_header('Location', '/moved'); self.end_headers(); return
            if self.path.endswith('/zones/mine.test.') and state['zone'] is not None:
                self.reply(200, state['zone']); return
            self.reply(404, {})
        def do_POST(self):
            if self.path != '/api/v1/servers/localhost/zones' or state['zone'] is not None:
                self.reply(422, {}); return
            state['zone'] = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['writes'] += 1
            self.reply(201, state['zone'])
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        t = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}); t.start()
        try: yield [f'http://127.0.0.1:{server.server_port}', 'fixture-key'], state
        finally: server.shutdown(); t.join()


class Provision(unittest.TestCase):
    def test_create_readback_idempotence_and_authoritative_responses_on_both_transports(self):
        from dnsops import provision
        with local_api() as (a, za), local_api() as (b, zb), patch('dnsops.referral'):
            cfg = {**CFG, 'dns': [a, b]}
            seen = set()
            def wire(q, host, timeout):
                kind = dns.rdatatype.to_text(q.question[0].rdtype)
                self.assertFalse(q.flags & dns.flags.RD)
                zone = za if host == CFG['ns_ipv4'][0] else zb
                rr, = [s for s in zone['zone']['rrsets'] if s['type'] == kind]
                r = dns.message.make_response(q); r.flags |= dns.flags.AA
                r.answer.append(dns.rrset.from_text('mine.test.', 300, 'IN', kind, *[v['content'] for v in rr['records']]))
                seen.add((kind, host)); return r
            with patch('dnsops.dns.query.tcp', side_effect=wire) as tcp, patch('dnsops.dns.query.udp', side_effect=wire) as udp:
                provision(SITE, cfg); provision(SITE, cfg)
                self.assertEqual(za['zone'], zb['zone']); self.assertEqual((za['writes'], zb['writes']), (1, 1))
                self.assertEqual(seen, {(k, h) for k in ('A', 'NS', 'SOA') for h in CFG['ns_ipv4']})
                self.assertEqual(tcp.call_count, 12); self.assertEqual(udp.call_count, 12)
            with patch('dnsops.dns.query.tcp', side_effect=wire), patch('dnsops.dns.query.udp', side_effect=lambda q, *a, **kw: dns.message.make_response(q)):
                with self.assertRaisesRegex(ValueError, 'publication pending'): provision(SITE, cfg)

    def test_existing_conflict_on_secondary_leaves_primary_untouched(self):
        from dnsops import provision
        with local_api() as (a, za), local_api() as (b, zb), patch('dnsops.referral'):
            zb['zone'] = {'kind': 'Native', 'name': 'mine.test.', 'rrsets': []}
            with self.assertRaisesRegex(ValueError, 'DNS conflict'): provision(SITE, {**CFG, 'dns': [a, b]})
            self.assertEqual((za['writes'], zb['writes']), (0, 0))

    def test_api_does_not_forward_key_on_redirect(self):
        from dnsops import api
        with local_api() as (endpoint, state):
            state['redirect'] = True
            with self.assertRaises(urllib.error.HTTPError) as caught: api(endpoint, '/mine.test.')
            caught.exception.close()
            self.assertFalse(state['followed'])
