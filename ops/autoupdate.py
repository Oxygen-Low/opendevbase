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


def _copy(source, destination, mode):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    os.chmod(destination, mode)


def _copy_tree(source, destination):
    # Rename into place so a page load never sees a half-copied asset tree.
    staged = destination.parent / (destination.name + '.next')
    previous = destination.parent / (destination.name + '.old')
    shutil.rmtree(staged, ignore_errors=True)
    shutil.rmtree(previous, ignore_errors=True)
    shutil.copytree(source, staged)
    if destination.exists():
        destination.rename(previous)
    staged.rename(destination)
    shutil.rmtree(previous, ignore_errors=True)


def _targets():
    """(checkout-relative source, installed destination, mode) for the control plane.

    Deliberately excludes sudoers, sshd config and /usr/local/sbin helpers: a bad
    one of those can lock an operator out of a remote host, so they stay manual.
    """
    return [
        ('ops/access.py', OPS / 'access.py', 0o644),
        ('ops/accounts.py', OPS / 'accounts.py', 0o644),
        ('ops/core.py', OPS / 'core.py', 0o644),
        ('ops/dnsops.py', OPS / 'dnsops.py', 0o644),
        ('ops/dnsrecords.py', OPS / 'dnsrecords.py', 0o644),
        ('ops/deploy.py', OPS / 'deploy.py', 0o644),
        ('ops/tlsops.py', OPS / 'tlsops.py', 0o644),
        ('ops/autoupdate.py', OPS / 'autoupdate.py', 0o755),
        ('ops/broker.py', OPS / 'broker.py', 0o755),
        ('server/package.json', SERVER / 'package.json', 0o644),
        ('server/package-lock.json', SERVER / 'package-lock.json', 0o644),
        ('server/panel.js', SERVER / 'panel.js', 0o644),
        ('server/panel-main.js', SERVER / 'panel-main.js', 0o644),
        ('ops/Caddyfile', CADDYFILE, 0o644),
        ('ops/odb-tenant-limits.conf', TENANT_LIMITS, 0o644),
        ('ops/caddy-override.conf', CADDY_OVERRIDE, 0o644),
        *[('ops/' + unit, UNITS / unit, 0o644) for unit in UNIT_FILES],
    ]


def install(checkout, build):
    """Reinstall the control plane. Tenant releases and vhosts are not touched."""
    if build:
        run(NPM, '--prefix', str(checkout), 'ci', '--no-audit', '--no-fund',
            '--ignore-scripts', timeout=900)
        run(NPM, '--prefix', str(checkout), 'run', 'build', timeout=900)
    browser = checkout / 'dist/OpenDevBase/browser'
    if not (browser / 'index.html').is_file():
        raise RuntimeError('release has no browser build')
    for source, destination, mode in _targets():
        _copy(checkout / source, destination, mode)
    _copy_tree(browser, WWW)
    run(NPM, '--prefix', str(SERVER), 'ci', '--omit=dev', '--ignore-scripts', timeout=600)
    run(SYSTEMCTL, 'daemon-reload')
    run(SYSTEMCTL, 'restart', 'odb-panel')
    run(SYSTEMCTL, 'reload', 'caddy')


def main():
    if os.geteuid() != 0:
        raise PermissionError('root helper only')
    with CONFIG.open() as handle:
        cfg = json.load(handle)
    opts = settings(cfg)
    if opts is None:
        syslog.syslog(syslog.LOG_INFO, 'OpenDevBase autoupdate disabled')
        return
    target = advance(opts['checkout'], opts['url'], opts['ref'])
    if target is None:
        return
    syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase autoupdate {target[:12]} installing')
    install(opts['checkout'], opts['build'])
    syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase autoupdate {target[:12]} installed')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        syslog.syslog(syslog.LOG_WARNING, 'OpenDevBase autoupdate failure: ' + type(exc).__name__)
        sys.exit('OpenDevBase: automated update needs operator review')