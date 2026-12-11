import base64, tempfile, unittest
from pathlib import Path
from cryptography.hazmat.primitives.serialization import load_der_public_key
from mailkeys import public_key

class Keys(unittest.TestCase):
    def test_stable_rsa_key_and_no_silent_regeneration(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'a.test.odb1.key'; pub=public_key(path,True)
            self.assertEqual(load_der_public_key(base64.b64decode(pub)).key_size,2048)
            self.assertEqual(public_key(path,False),pub)
            self.assertEqual(path.stat().st_mode & 0o777,0o640)
            path.unlink()
            with self.assertRaises(FileNotFoundError): public_key(path,False)
