import base64
import os
import tempfile
from pathlib import Path
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import rsa


def public_key(path, allow_create):
    # Parent directory and filenames are broker-controlled; no tenant writes. Caller holds the zone lock.
    if allow_create and not path.exists():
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        fd,tmp=tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd,'wb') as out:
                out.write(key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.TraditionalOpenSSL,ser.NoEncryption()))
                out.flush(); os.fchown(out.fileno(),-1,path.parent.stat().st_gid); os.fchmod(out.fileno(),0o640); os.fsync(out.fileno())
            os.link(tmp,path)   # never replace a live signing key
            dfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try: os.fsync(dfd)
            finally: os.close(dfd)
        finally: Path(tmp).unlink(missing_ok=True)
    key=ser.load_pem_private_key(path.read_bytes(),password=None)
    if not isinstance(key,rsa.RSAPrivateKey) or key.key_size!=2048: raise RuntimeError('unexpected signing key')
    return base64.b64encode(key.public_key().public_bytes(ser.Encoding.DER,ser.PublicFormat.SubjectPublicKeyInfo)).decode('ascii')
