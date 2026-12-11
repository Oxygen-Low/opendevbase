import unittest
from unittest.mock import MagicMock,patch
from dnsops import api

class Patch(unittest.TestCase):
    def test_patch_accepts_http_204(self):
        opener=MagicMock(); opener.open.return_value.__enter__.return_value.read.return_value=b''
        with patch('urllib.request.build_opener',return_value=opener):
            self.assertIsNone(api(('http://127.0.0.1:8081','fixture'),'/shop.test.',{'rrsets':[]},method='PATCH'))
        self.assertEqual(opener.open.call_args.args[0].get_method(),'PATCH')
