"""SSH-only host access. Never dispatch these entry points from HTTP."""
import os
import fcntl
from pathlib import Path
import subprocess

from core import admin, role, username

SERVICE = '/opt/opendevbase/ops/broker.py'
TENANTS = Path('/srv/opendevbase/users')
ROOTFS = '/opt/opendevbase/runtime'
SFTP = '/usr/lib/openssh/sftp-server'


def _slice(caller):
    if caller != 'root':
        username(caller)
    return 'odbhost-' + caller.replace('-', '') + '.slice'


def require_host_role(db, caller, mode):
    admin(db, caller)
    if mode == 'shell':
        return ['/bin/bash', '-l']
    if mode == 'files':
        return [SFTP]
    raise ValueError('invalid SSH operation')


def session_argv(db, caller, mode):
    if mode not in ('shell', 'files'):
        raise ValueError('invalid SSH operation')
    args = ['/usr/bin/systemd-run', '--quiet', '--wait', '--collect', '--service-type=exec',
            '--pty' if mode == 'shell' else '--pipe']
    if role(db, caller) == 'admin':
        # Reauthorize after systemd has enrolled the process in the killable
        # slice. This also closes the session-start versus demotion race.
        return args + ['--slice=' + _slice(caller), SERVICE, 'host-session', caller, mode]
    args.append('--slice=odbtenant-' + username(caller).replace('-', '') + '.slice')
    home = TENANTS / username(caller)
    properties = [f'User={caller}', f'RootDirectory={ROOTFS}', f'BindReadOnlyPaths={home}:/sites',
                  'WorkingDirectory=/sites', 'ProtectSystem=strict', 'ProtectHome=yes',
                  'ProtectProc=invisible', 'ProcSubset=pid', 'PrivateNetwork=yes', 'PrivateDevices=yes',
                  'InaccessiblePaths=/var/tmp', 'TemporaryFileSystem=/tmp:size=32M,nr_inodes=8192,mode=1777',
                  'NoNewPrivileges=yes', 'CapabilityBoundingSet=', 'RestrictNamespaces=yes',
                  'ProtectKernelTunables=yes', 'ProtectKernelModules=yes', 'ProtectControlGroups=yes',
                  'RestrictAddressFamilies=AF_INET AF_UNIX', 'RestrictSUIDSGID=yes',
                  'CPUQuota=50%', 'MemoryMax=128M', 'TasksMax=32', 'RuntimeMaxSec=3600']
    for prop in properties:
        args.extend(['-p', prop])
    return args + (['/bin/bash', '-l'] if mode == 'shell' else [SFTP, '-R', '-d', '/sites'])


def open_session(db, caller, mode):
    args = session_argv(db, caller, mode)
    if 'host-session' not in args:
        # Only root may change this parent. The site's runtime cannot modify it.
        home = TENANTS / username(caller)
        home.mkdir(exist_ok=True)
        home.chmod(0o755)
        for slot in range(4):
            lease = Path('/var/lib/opendevbase') / f'ssh-{caller}-{slot}.lock'
            with lease.open('a') as handle:
                try: fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError: continue
                subprocess.run(args, check=True)
                return
        raise PermissionError('too many active SSH channels')
    os.execv(args[0], args)


def stop_host_sessions(caller):
    unit = _slice(caller)
    show = ['/usr/bin/systemctl', 'show', '--property=LoadState', '--value', unit]
    # An admin need not have opened any SSH channel. A missing slice is safe;
    # a failed D-Bus request is not evidence of a successful revocation.
    state = subprocess.run(show, capture_output=True, text=True, timeout=8)
    if state.stdout.strip() == 'not-found':
        return
    state.check_returncode()
    subprocess.run(['/usr/bin/systemctl', 'stop', unit], check=True, timeout=45)
    active = subprocess.check_output(['/usr/bin/systemctl', 'show', '-p', 'ActiveState', '--value', unit],
                                     text=True, timeout=8).strip()
    if active not in ('inactive', 'failed'):
        raise RuntimeError('host session revocation pending')
