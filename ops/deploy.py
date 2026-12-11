"""Root broker adapter: only trusted commands run outside the release sandbox."""
import ctypes
import fcntl
import ipaddress
import json
import os
import pwd
from pathlib import Path
import re
import shlex
import shutil
import socket
import stat
import subprocess
import syslog
import tempfile
import time
import uuid

from core import owned, repo, username
from dnsops import referral

BASE = Path('/srv/opendevbase/users')
STATE = Path('/var/lib/opendevbase')
MOUNTS = STATE / 'mounts'
VHOSTS = Path('/etc/caddy/odb-sites')
SYSTEMCTL = '/usr/bin/systemctl'
SOCKETS = Path('/run/odb-sites')
CGROUPS = Path('/sys/fs/cgroup')
REVIEW = 'release state uncertain; operator review required'
# The broker holds a reachable listener throughout the build. Test its denial
# inside this exact cgroup, before a single byte of tenant code is fetched.
CANARY = '''const s=require('node:net').connect(+process.env.ODB_CANARY_PORT,'127.0.0.1');
s.once('connect',()=>process.exit(1));
s.once('error',e=>process.exit(['EPERM','EACCES','ETIMEDOUT'].includes(e.code)?0:1));
s.setTimeout(2000,()=>process.exit(0));'''


def build_args(user, path, url, origin):
    if user != 'odb-buildroot':
        username(user)
    repo(url)
    if not re.fullmatch(r'/[a-zA-Z0-9_./-]+', str(path)) or '..' in path.parts:
        raise ValueError('invalid build path')
    props = [f'User={user}', 'RootDirectory=/opt/opendevbase/runtime', f'BindPaths={path}:/app',
             'WorkingDirectory=/app', 'ProtectSystem=strict', 'ReadWritePaths=/app', 'ProtectHome=yes',
             'PrivateDevices=yes', 'PrivateUsers=yes', 'PrivateIPC=yes', 'ProtectProc=invisible', 'ProcSubset=pid',
             'ProtectControlGroups=yes', 'ProtectKernelModules=yes', 'ProtectKernelTunables=yes',
             'NoNewPrivileges=yes', 'CapabilityBoundingSet=', 'RestrictAddressFamilies=AF_INET',
             'SystemCallArchitectures=native', 'SystemCallErrorNumber=EPERM', 'RestrictNamespaces=yes', 'RestrictSUIDSGID=yes',
             'RestrictRealtime=yes', 'SystemCallFilter=~@mount @swap @reboot @raw-io @debug @obsolete bind listen accept accept4 io_uring_setup',
             'InaccessiblePaths=/var/tmp', 'TemporaryFileSystem=/tmp:size=192M,nr_inodes=32768,mode=1777',
             'RuntimeMaxSec=180', 'TimeoutStopSec=8', 'MemoryMax=640M', 'MemorySwapMax=0', 'CPUQuota=100%',
             'TasksMax=96', 'LimitCORE=0', 'UMask=0022', 'StandardOutput=null', 'StandardError=null']
    props += ['IPAddressDeny=' + x for x in ('localhost', '0.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12',
              '192.168.0.0/16', '169.254.0.0/16', '100.64.0.0/10', '198.18.0.0/15', '224.0.0.0/4',
              '240.0.0.0/4', str(ipaddress.IPv4Address(origin)) + '/32')]
    script = (f'/usr/bin/node -e {shlex.quote(CANARY)}; '
              'git -c protocol.allow=never -c protocol.https.allow=always -c http.followRedirects=false '
              '-c core.hooksPath=/dev/null clone --depth 1 --no-recurse-submodules -- "$1" .; '
              'test -f package.json; if test -f package-lock.json; then npm ci --no-audit --no-fund; fi')
    return ['/usr/bin/systemd-run', '--quiet', '--collect', '--wait', '--service-type=exec',
            '--no-ask-password', '--expand-environment=no', '--unit=odb-build-' + path.name + '.service',
            '--setenv=HOME=/tmp', '--setenv=GIT_TERMINAL_PROMPT=0',
            *(v for prop in props for v in ('-p', prop)), '/bin/sh', '-eu', '-c', script, 'odb-build', url]


def run(*args):
    subprocess.run(args, check=True, timeout=205 if args[0] == '/usr/bin/systemd-run' else 18,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _property(unit, prop):
    return subprocess.check_output([SYSTEMCTL, 'show', '--property=' + prop, '--value', '--', unit],
                                   text=True, timeout=5, stderr=subprocess.DEVNULL).strip()


def _active_state(unit):
    state = _property(unit, 'ActiveState')
    if state not in ('inactive', 'failed'):
        return state
    group = _property(unit, 'ControlGroup')
    if group:
        events = CGROUPS / group.lstrip('/') / 'cgroup.events'
        try: fields = dict(line.split() for line in events.read_text().splitlines())
        except FileNotFoundError:
            # A removed cgroup cannot contain processes. A missing cgroups-v2
            # mount is not the same thing; retain the checkout when uncertain.
            if not (CGROUPS / 'cgroup.controllers').is_file(): raise RuntimeError(REVIEW) from None
        else:
            if fields.get('populated') != '0': return 'occupied'
    return state


def _control_dir(path, private=False):
    st = path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & (0o077 if private else 0o022)):
        raise PermissionError('unsafe hosting directory')


def _check_quota(uid):
    # Query the actual ext4 mount and this UID, not an assumed /etc/fstab entry.
    raw = subprocess.check_output(['/usr/bin/findmnt', '--json', '--mountpoint', str(BASE.parent),
                                   '-o', 'SOURCE,FSTYPE,OPTIONS'], stderr=subprocess.DEVNULL, timeout=5)
    fs, = json.loads(raw)['filesystems']
    if fs['fstype'] != 'ext4' or 'usrquota' not in fs['options'].split(','):
        raise RuntimeError('tenant quota required')
    # Linux <linux/quota.h>: QCMD(Q_GETQUOTA, USRQUOTA), struct if_dqblk.
    class Quota(ctypes.Structure):
        _fields_ = [(key, ctypes.c_uint64) for key in ('blocks', 'bsoft', 'used', 'inodes', 'isoft', 'files', 'btime', 'itime')] + [('valid', ctypes.c_uint32)]
    result = Quota()
    get = ctypes.CDLL(None).quotactl
    get.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
    if (get(ctypes.c_int(0x80000700), os.fsencode(fs['source']), uid, ctypes.byref(result)) != 0
            or result.valid & 5 != 5 or not (0 < result.blocks <= 1048576 and 0 < result.inodes <= 65536)):
        raise RuntimeError('tenant quota required')


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise RuntimeError(REVIEW)
    return value


def _site_dir(site):
    if site['owner'] != 'root': username(site['owner'])
    name = site['name']
    label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    if len(name) > 253 or not re.fullmatch(label + r'(?:\.' + label + ')+', name):
        raise RuntimeError(REVIEW)
    return BASE / site['owner'] / name


def _remove_tree(path):
    if not shutil.rmtree.avoids_symlink_attacks or not stat.S_ISDIR(path.lstat().st_mode):
        raise RuntimeError(REVIEW)
    shutil.rmtree(path)


def prepare(site, url, origin):
    repo(url)
    directory = _site_dir(site)
    user = site['owner'] if site['owner'] != 'root' else 'odb-buildroot'
    account = pwd.getpwnam(user)
    if account.pw_uid == 0 or account.pw_gid == 0:
        raise PermissionError('privileged build identity')
    _check_quota(account.pw_uid)
    _control_dir(BASE, private=True)
    _control_dir(MOUNTS, private=True)
    for parent in (directory.parent, directory):
        try: parent.mkdir(mode=0o755)
        except FileExistsError: pass
        else: parent.chmod(0o755)  # root broker umask is 077
        _control_dir(parent)
    release = uuid.uuid4().hex
    tree = directory / release
    args = build_args(user, tree, url, origin)
    tree.mkdir(mode=0o755)
    try:
        os.chown(tree, account.pw_uid, account.pw_gid)
        tree.chmod(0o755)
        with socket.socket(socket.AF_INET) as canary:
            canary.bind(('127.0.0.1', 0)); canary.listen(2)
            with socket.create_connection(canary.getsockname(), timeout=1):
                conn, _ = canary.accept(); conn.close()
            run(args[0], '--setenv=ODB_CANARY_PORT=' + str(canary.getsockname()[1]), *args[1:])
        (MOUNTS / release).symlink_to(tree)
    except subprocess.TimeoutExpired:
        # The transient request could still be in flight. Leave this quota-bound
        # tree alone; RuntimeMaxSec and the unit's control group limit the build.
        raise RuntimeError(REVIEW) from None
    except Exception:
        if _active_state('odb-build-' + release + '.service') not in ('inactive', 'failed'):
            raise RuntimeError(REVIEW) from None
        _remove_tree(tree)
        raise
    return release


def probe(path, host, attempts=8):
    for attempt in range(attempts):
        r = subprocess.run(['/usr/bin/curl', '-q', '--silent', '--noproxy', '*', '--max-time', '2',
                            '--proto', '=http', '--unix-socket', str(path), '--header', 'Host: ' + host,
                            '--output', '/dev/null', '--write-out', '%{http_code}', 'http://localhost/'],
                           capture_output=True, timeout=4, stdin=subprocess.DEVNULL)
        if not r.returncode and re.fullmatch(rb'2\d\d', r.stdout): return
        if attempt + 1 < attempts: time.sleep(.5)
    raise RuntimeError('release failed the HTTP health check')


def retire(site, release):
    if release is None: return
    tree = _site_dir(site) / _identifier(release)
    link = MOUNTS / release
    _control_dir(BASE, private=True)
    _control_dir(MOUNTS, private=True)
    _control_dir(tree.parent.parent); _control_dir(tree.parent)
    if not link.is_symlink() or link.readlink() != tree or not stat.S_ISDIR(tree.lstat().st_mode):
        raise RuntimeError(REVIEW)
    app, sock, bridge = 'odb-app@' + release + '.service', 'odb-web@' + release + '.socket', 'odb-web@' + release + '.service'
    run(SYSTEMCTL, 'disable', app, sock)
    run(SYSTEMCTL, 'stop', sock)  # prevent reactivation while stopping the bridge/app
    run(SYSTEMCTL, 'stop', bridge, app)
    if (any(_active_state(u) not in ('inactive', 'failed') for u in (sock, bridge, app))
            or any(_property(u, 'UnitFileState') != 'disabled' for u in (sock, app))):
        raise RuntimeError(REVIEW)
    _remove_tree(tree)
    link.unlink()


def _vhost(name, release):
    return (f'{name} {{\n reverse_proxy unix//run/odb-sites/{_identifier(release)}.sock\n}}\n').encode()


def _check_vhost(path, expected):
    if path.is_symlink(): raise RuntimeError(REVIEW)
    try: actual = path.read_bytes()
    except FileNotFoundError: actual = None
    if actual != expected: raise RuntimeError(REVIEW)


def _replace(path, data):
    if data is None:
        path.unlink(missing_ok=True)
    else:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.odb-', delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(data); f.flush(); os.fchmod(f.fileno(), 0o644); os.fsync(f.fileno())
                os.replace(tmp, path)
            finally: tmp.unlink(missing_ok=True)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(directory)
    finally: os.close(directory)


def deploy(db, actor, sid, url, cfg):
    site = owned(db, actor, sid)
    if not site['live']: raise ValueError('activate DNS first')
    repo(url)
    _control_dir(STATE, private=True)
    _control_dir(VHOSTS)
    with (STATE / (_identifier(site['id']) + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        site = owned(db, actor, sid)
        if not site['live']: raise ValueError('activate DNS first')
        _site_dir(site)
        referral(site, cfg)
        name, old = site['name'], site['release']
        previous = _vhost(name, old) if old is not None else None
        conf = VHOSTS / (name + '.caddy')
        _check_vhost(conf, previous)  # crash/manual edit: reconcile before any new build
        candidate = prepare(site, url, cfg['origin'])
        cleanup = candidate
        try:
            run(SYSTEMCTL, 'enable', '--now', 'odb-app@' + candidate + '.service')
            run(SYSTEMCTL, 'enable', '--now', 'odb-web@' + candidate + '.socket')
            probe(SOCKETS / (candidate + '.sock'), name)
            with (STATE / 'caddy.lock').open('a') as gate:
                fcntl.flock(gate, fcntl.LOCK_EX)
                _check_vhost(conf, previous)
                cleanup = None  # from here both targets may be serving until proven otherwise
                try:
                    _replace(conf, _vhost(name, candidate))
                    run(SYSTEMCTL, 'reload', 'caddy')
                    with db:
                        changed = db.execute('UPDATE sites SET release=? WHERE id=? AND owner=? AND live=1 AND release IS ?',
                                             (candidate, sid, actor, old)).rowcount
                        if changed != 1: raise RuntimeError(REVIEW)
                except Exception:
                    try:
                        _replace(conf, previous)
                        run(SYSTEMCTL, 'reload', 'caddy')
                    except Exception:
                        raise RuntimeError(REVIEW) from None
                    cleanup = candidate
                    raise
                cleanup = old
        finally:
            if cleanup == candidate: retire(site, candidate)
        # A completed promotion and a failed garbage collection are different
        # outcomes. Never roll back or report that the old release is serving.
        result = {'release': candidate, 'url': 'https://' + name}
        if old is not None:
            try: retire(site, old)
            except Exception:
                result['warning'] = 'old release cleanup requires operator review'
                syslog.syslog(syslog.LOG_WARNING, f'OpenDevBase cleanup pending site={sid} release={old}')
        return result
