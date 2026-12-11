#!/usr/bin/python3 -I
"""Keep the installed OpenDevBase control plane current from its Git remote.

Root-only, driven by odb-autoupdate.timer every 10 minutes. It fetches the
operator-configured branch of the operator-configured public repository, and only
when the reviewed checkout can fast-forward to it, reinstalls the control plane
(ops modules, panel server, static build, systemd units) and restarts the panel.

Tenant releases (odb-app@*, odb-web@*) and their vhosts are never named or
touched, so a running domain keeps serving across an update.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import syslog

# The fixed sudo entry point installs its modules beside it and runs isolated.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import repo  # public github.com HTTPS only; rejects ssh and credentials

STATE = Path('/var/lib/opendevbase')
CONFIG = Path('/etc/opendevbase/config.json')
CHECKOUT = STATE / 'release'
OPS = Path('/opt/opendevbase/ops')
SERVER = Path('/opt/opendevbase/server')
WWW = Path('/var/www/opendevbase')
UNITS = Path('/etc/systemd/system')
CADDYFILE = Path('/etc/caddy/Caddyfile')
TENANT_LIMITS = Path('/etc/systemd/system/odbtenant-.slice.d/limits.conf')
CADDY_OVERRIDE = Path('/etc/systemd/system/caddy.service.d/odb.conf')
GIT = '/usr/bin/git'
SYSTEMCTL = '/usr/bin/systemctl'
NPM = '/usr/bin/npm'
REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,99}')
REVIEW = 'automated update requires operator review'
ENV = {**os.environ, 'GIT_TERMINAL_PROMPT': '0'}
# Confine the fetch to public HTTPS: no ssh, and no hook or redirect can run.
GIT_CONF = ('-c', 'protocol.allow=never', '-c', 'protocol.https.allow=always',
            '-c', 'core.hooksPath=/dev/null', '-c', 'http.followRedirects=false')
UNIT_FILES = ('odb-app@.service', 'odb-web@.socket', 'odb-web@.service', 'odb-panel.service',
              'odb-revoke.service', 'odb-revoke.timer', 'odb-autoupdate.service',
              'odb-autoupdate.timer')


def settings(cfg):
    """Validated updater configuration, or None when autoupdate is disabled."""
    url = cfg.get('update_repo')
    if url is None:
        return None
    try:
        repo(url)
        ref = cfg.get('update_ref', 'main')
        if not isinstance(ref, str) or not REF.fullmatch(ref) or '..' in ref:
            raise ValueError
        checkout = Path(cfg.get('update_checkout', str(CHECKOUT)))
    except (TypeError, ValueError):
        raise RuntimeError(REVIEW) from None
    return {'url': url, 'ref': ref, 'checkout': checkout,
            'build': cfg.get('update_build', True) is not False}


def run(*args, timeout=180):
    subprocess.run(args, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=ENV)


def capture(*args, timeout=15):
    return subprocess.check_output(args, text=True, timeout=timeout,
                                   stderr=subprocess.DEVNULL, env=ENV).strip()


def git(checkout, *args, timeout=120):
    run(GIT, '-C', str(checkout), *GIT_CONF, *args, timeout=timeout)


def advance(checkout, url, ref):
    """Fast-forward the checkout to `ref` on `url`; return the new revision or None.

    Never merges, never resets, never rewrites history, never touches a dirty
    tree: an update an operator must review is refused instead of forced.
    """
    if not (checkout / '.git').exists():
        raise RuntimeError(REVIEW)
    if capture(GIT, '-C', str(checkout), 'status', '--porcelain'):
        raise RuntimeError(REVIEW)
    git(checkout, 'fetch', '--quiet', '--no-tags', url, ref)
    target = capture(GIT, '-C', str(checkout), 'rev-parse', '--verify', 'FETCH_HEAD')
    if target == capture(GIT, '-C', str(checkout), 'rev-parse', 'HEAD'):
        return None
    ancestor = subprocess.run([GIT, '-C', str(checkout), 'merge-base', '--is-ancestor',
                               'HEAD', 'FETCH_HEAD'], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=ENV)
    if ancestor.returncode != 0:
        raise RuntimeError(REVIEW)
    git(checkout, 'merge', '--ff-only', '--no-edit', 'FETCH_HEAD')
    return target