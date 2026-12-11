"""Owner-visible Let's Encrypt certificate state for a hosted domain.

Caddy terminates TLS for every published site and manages a certificate from a
public ACME CA (Let's Encrypt by default) automatically. This module reads the
certificate Caddy actually stored, so an owner can confirm the domain is secured
and re-trigger issuance after a transient ACME failure. It never talks to the CA.
"""
import re
import subprocess
import time
from pathlib import Path

from core import owned

STORAGE = Path('/var/lib/caddy/.local/share/caddy')
VHOSTS = Path('/etc/caddy/odb-sites')
_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'


def name(site):
    value = site['name']
    if (not isinstance(value, str) or len(value) > 253
            or not re.fullmatch(_LABEL + r'(?:\.' + _LABEL + r')+', value)):
        raise ValueError('invalid site name')
    return value


def storage(cfg):
    # Optional override; the default is the file_system path Caddy uses under systemd.
    return Path(cfg.get('caddy_storage', STORAGE))


def _issuer(certificate):
    from cryptography import x509
    for oid in (x509.NameOID.ORGANIZATION_NAME, x509.NameOID.COMMON_NAME):
        attributes = certificate.issuer.get_attributes_for_oid(oid)
        if attributes:
            return attributes[0].value
    return certificate.issuer.rfc4514_string()


def _parse(path, host):
    from cryptography import x509
    try:
        certificate = x509.load_pem_x509_certificate(path.read_bytes())
    except Exception:
        raise ValueError('invalid certificate') from None
    try:
        names = {value.lower() for value in certificate.extensions.get_extension_for_class(
            x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)}
    except x509.ExtensionNotFound:
        names = set()
    if host not in names:  # a certificate that does not cover the domain is not ours
        raise ValueError('invalid certificate')
    return {'issuer': _issuer(certificate),
            'expires': int(certificate.not_valid_after_utc.timestamp())}


def status(site, cfg, now=None):
    """The certificate Caddy serves for this domain: {state, issuer, expires, days}.

    A pure local read. An unparseable or wrong-name file is ignored, never adopted.
    """
    host = name(site)
    moment = int(time.time() if now is None else now)
    best = None
    for path in sorted(storage(cfg).glob('certificates/*/' + host + '/' + host + '.crt')):
        try:
            found = _parse(path, host)
        except ValueError:
            continue
        if best is None or found['expires'] > best['expires']:
            best = found
    if best is None:
        return {'state': 'pending', 'issuer': None, 'expires': None, 'days': None}
    return {'state': 'expired' if best['expires'] <= moment else 'secured',
            'issuer': best['issuer'], 'expires': best['expires'],
            'days': (best['expires'] - moment) // 86400}


def published(site, cfg):
    """True once Caddy's config names the domain (the deploy flow writes the vhost)."""
    return (VHOSTS / (name(site) + '.caddy')).is_file()


def reload_caddy():
    subprocess.run(['/usr/bin/systemctl', 'reload', 'caddy'], check=True, timeout=30,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def secure(db, actor, sid, cfg):
    """Ask Caddy to (re)obtain the certificate for an owned, published domain.

    Delegation is re-proved first, so a domain that no longer points here is never
    handed to a certificate authority. Issuance is asynchronous; the returned status
    is read straight back and is normally still `pending`.
    """
    site = owned(db, actor, sid)
    if not site['live']:
        raise ValueError('activate DNS first')
    if not site['release'] or not published(site, cfg):
        raise ValueError('publish a release before requesting a certificate')
    from dnsops import referral
    referral(site, cfg)
    reload_caddy()
    return status(site, cfg)

