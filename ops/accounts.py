"""Provision a new managed account; never adopt an existing Linux identity."""
import base64
import os
import pwd
import subprocess
from pathlib import Path

from core import admin, username

KEYS = Path('/etc/ssh/odb-keys')


def verify_os_identity(db, name, uid):
    if name == 'root' and uid == 0:
        return
    bound = db.execute('SELECT uid FROM os_identities WHERE name=?', (username(name),)).fetchone()
    if uid <= 0 or bound is None or bound['uid'] != uid:
        raise PermissionError('OS identity requires reconciliation')


def keyline(text):
    fields = text.split() if isinstance(text, str) else []
    if len(fields) != 2 or fields[0] != 'ssh-ed25519':
        raise ValueError('paste key type and public blob only')
    raw = base64.b64decode(fields[1], validate=True)
    header = bytes.fromhex('0000000b') + b'ssh-ed25519' + bytes.fromhex('00000020')
    if len(raw) != len(header) + 32 or not raw.startswith(header):
        raise ValueError('invalid Ed25519 key')
    return ' '.join(fields) + '\n'


def create(db, actor, name, key):
    admin(db, actor)
    username(name)
    line = keyline(key)
    if db.execute('SELECT 1 FROM os_identities WHERE name=?',(name,)).fetchone():
        raise ValueError('account name already in use')
    if db.execute('''SELECT 1 FROM users WHERE name=? UNION ALL
                     SELECT 1 FROM sites WHERE owner=? UNION ALL
                     SELECT 1 FROM tokens WHERE name=? LIMIT 1''', (name, name, name)).fetchone():
        raise ValueError('account name already in use')
    try:
        (KEYS / name).lstat()  # A dangling link is still an occupied name.
    except FileNotFoundError:
        pass
    else:
        raise ValueError('SSH key path already exists')
    try:
        pwd.getpwnam(name)
    except KeyError:
        pass
    else:
        raise ValueError('OS account already exists')
    # Commit a tombstone before touching Linux. NULL uid is never a usable
    # identity, even after a process crash or a failed quota/key operation.
    with db:
        db.execute('INSERT INTO os_identities(name,uid) VALUES(?,NULL)', (name,))
    # Install quota before allowing the first login. On partial failure do not
    # delete or adopt an OS account automatically; reconciliation is manual.
    subprocess.run(['/usr/sbin/useradd', '--no-create-home', '--home-dir', '/var/empty',
                    '--shell', '/bin/sh', '-G', 'odb-members', name], check=True, timeout=20)
    subprocess.run(['/usr/sbin/setquota', '-u', name, '0', '1048576', '0', '65536',
                    '/srv/opendevbase'], check=True, timeout=10)
    account = pwd.getpwnam(name)
    if account.pw_uid <= 0 or account.pw_gid <= 0:
        raise PermissionError('invalid Linux identity')
    with (KEYS / name).open('x') as f:
        f.write(line)
    os.chmod(KEYS / name, 0o644)
    with db:
        db.execute('UPDATE os_identities SET uid=? WHERE name=? AND uid IS NULL', (account.pw_uid,name))
        db.execute('INSERT INTO users VALUES(?,?)', (name, 'user'))
