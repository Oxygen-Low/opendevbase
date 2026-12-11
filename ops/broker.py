#!/usr/bin/python3 -I
"""Fixed sudo entry point. Install with its modules in a root-owned directory."""
import fcntl
import json
import os
from pathlib import Path
import pwd
import sqlite3
import sys
import syslog
import time

# Isolated mode ignores user/site environment and the caller's working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from access import open_session, require_host_role, stop_host_sessions
from accounts import create, verify_os_identity
from core import change, connect, digest, issue, owned, principal, redeem, reserve, role, servers

STATE = Path('/var/lib/opendevbase')
CONFIG = Path('/etc/opendevbase/config.json')
PARAMS = {'mail-list': ('id',), 'mail-create': ('id','local','password'), 'dns-list': ('id',), 'dns-add': ('id','name','type','content'), 'dns-remove': ('id','record'), 'tls-status': ('id',), 'tls-secure': ('id',), 'login': ('ticket',), 'status': (), 'logout': (), 'create': ('name', 'key'),
          'role': ('name', 'role'), 'add': ('domain',), 'activate': ('id',), 'deploy': ('id', 'repo')}


def activate(db, cfg, actor, sid):
    from dnsops import provision
    site = owned(db, actor, sid)
    with (STATE / ('zone-' + site['name'] + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        taken = db.execute('SELECT 1 FROM sites WHERE name=? AND live=1 AND id!=?',
                           (site['name'], site['id'])).fetchone()
        if taken:
            raise ValueError('zone already hosted; contact operator')
        if db.execute('SELECT 1 FROM mail_intents WHERE site_id=?',(sid,)).fetchone():
            from mailops import recheck
            recheck(db,site,cfg)
        else:
            provision(site,cfg)
        with db:
            db.execute('UPDATE sites SET live=1 WHERE id=?', (site['id'],))


def finish_revocation(db, name):
    # Serialize the timer and the interactive request for this target. A late
    # timer must not stop new legitimate sessions after a later re-promotion.
    from core import username
    with (STATE / ('revoke-' + username(name) + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if db.execute('SELECT 1 FROM revocations WHERE name=?', (name,)).fetchone():
            stop_host_sessions(name)
            with db:
                db.execute('DELETE FROM revocations WHERE name=?', (name,))


def reconcile(db):
    failures = []
    for row in db.execute('SELECT name FROM revocations').fetchall():
        try:
            finish_revocation(db, row['name'])
        except Exception:
            failures.append(row['name'])
    if failures:
        raise RuntimeError('host session revocation pending')


def rpc(db, cfg, req):
    op, args, token = req['op'], req.get('args', {}), req.get('token', '')
    if not isinstance(op, str) or op not in PARAMS or not isinstance(args, dict):
        raise ValueError('unknown operation')
    if set(args) != set(PARAMS[op]) or not all(isinstance(v, str) for v in args.values()) or not isinstance(token, str):
        raise ValueError('invalid arguments')
    if op in ('login', 'create', 'role'):
        # Hold the write lock from session validation until the account/role
        # actually changes. An old request cannot outrun its own revocation.
        db.execute('BEGIN IMMEDIATE')
    elif op == 'status':
        db.execute('BEGIN')
    try:
        now = int(time.time())
        if op == 'login':
            return {'session': redeem(db, args['ticket'], now)}
        actor = principal(db, token, now)
        level = role(db, actor)
        if op == 'mail-list':
            from mailops import account_page
            return account_page(db,cfg,actor,args['id'])
        if op == 'mail-create':
            from mailops import create_box
            result=create_box(db,cfg,STATE,token,args['id'],args['local'],args['password'])
            syslog.syslog(syslog.LOG_NOTICE,f'OpenDevBase actor={actor} op=mail-create')
            return result
        if op == 'dns-list':
            from dnsrecords import listing, live_site
            return listing(db, live_site(db, actor, args['id']))
        if op in ('dns-add', 'dns-remove'):
            from dnsrecords import add as add_record, live_site, remove as remove_record
            from mailops import zone_lock
            site = live_site(db, actor, args['id'])
            with zone_lock(STATE, site):  # cannot interleave with mailbox provisioning
                if op == 'dns-add':
                    add_record(db, site, cfg, args['name'], args['type'], args['content'])
                else:
                    remove_record(db, site, cfg, args['record'])
            syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase actor={actor} op={op}')
            return {'ok': True}
        if op in ('tls-status', 'tls-secure'):
            from dnsrecords import live_site
            from tlsops import secure, status
            site = live_site(db, actor, args['id'])
            if op == 'tls-status':
                return status(site, cfg)
            result = secure(db, actor, args['id'], cfg)
            syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase actor={actor} op=tls-secure')
            return result
        if op == 'status':
            sites = [dict(r) for r in db.execute('SELECT * FROM sites WHERE owner=? ORDER BY name', (actor,))]
            for site in sites:
                site['ns'] = servers(site, cfg['suffix'])
            users = [dict(r) for r in db.execute('SELECT u.name,u.role,r.name IS NOT NULL AS revoking FROM users u LEFT JOIN revocations r ON r.name=u.name ORDER BY u.name')] if level == 'admin' else []
            db.commit()
            return {'actor': actor, 'role': level, 'users': users, 'sites': sites}
        if op == 'logout':
            with db:
                db.execute('DELETE FROM tokens WHERE hash=?', (digest(token),))
        elif op == 'create':
            create(db, actor, args['name'], args['key'])
        elif op == 'role':
            change(db, actor, args['name'], args['role'])
            # The role and all tickets/sessions are already revoked even if the
            # service manager fails; return an error rather than claiming success.
            if args['role'] == 'user':
                finish_revocation(db, args['name'])
            syslog.syslog(syslog.LOG_NOTICE, f"OpenDevBase actor={actor} changed {args['name']} to {args['role']}")
        elif op == 'add':
            reserve(db, actor, args['domain'], cfg['parents'], cfg['suffix'])
        elif op == 'activate':
            activate(db, cfg, actor, args['id'])
        elif op == 'deploy':
            from deploy import deploy
            return deploy(db, actor, args['id'], args['repo'], cfg)
        syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase actor={actor} op={op}')
        return {'ok': True}
    except Exception:
        db.rollback()
        raise


PUBLIC_ERRORS = {'unsupported record type','invalid record name','invalid record content','unknown record','DNS record limit reached','hosting records are managed automatically','mail records are managed automatically','a CNAME cannot be the zone apex','a CNAME must be the only record at its name','DNS publication pending','publish a release before requesting a certificate','retry first mailbox in Webmail','mail DNS conflict','mail DNS publication pending','invalid mailbox name','use 16 to 128 visible ASCII characters','mailbox already exists','mailbox limit reached','mail is disabled','host session revocation pending', 'parent DS absent or removed must be confirmed', 'unknown operation', 'invalid arguments', 'admin required', 'invalid ticket', 'sign in again',
                 'activate DNS first', 'delegation pending at parent', 'not your site', '20-site limit',
                 'choose a supported registrable domain', 'invalid managed username', 'invalid role',
                 'unknown managed account', 'use a public github.com HTTPS repository', 'OS account already exists',
                 'zone already hosted; contact operator', 'DNS conflict: operator review required',
                 'authoritative publication pending', 'paste key type and public blob only', 'invalid Ed25519 key'}


def main():
    os.umask(0o077)
    if os.geteuid() != 0 or len(sys.argv) < 2:
        raise PermissionError('root helper only')
    mode = sys.argv[1]
    if mode == 'reconcile' and len(sys.argv)==2 and 'SUDO_UID' not in os.environ:
        db = connect(STATE / 'state.db')
        try: reconcile(db)
        finally: db.close()
        return
    if mode == 'host-session':
        if len(sys.argv) != 4 or 'SUDO_UID' in os.environ:
            raise PermissionError('system unit only')
        db = connect(STATE / 'state.db')
        verify_os_identity(db, sys.argv[2], pwd.getpwnam(sys.argv[2]).pw_uid)
        command = require_host_role(db, sys.argv[2], sys.argv[3]); db.close()
        os.execv(command[0], command)
    if len(sys.argv) != 2 or mode not in ('api', 'ticket', 'shell', 'files'):
        raise ValueError('unknown operation')
    caller_uid = int(os.environ.get('SUDO_UID', '0'))
    caller = pwd.getpwuid(caller_uid).pw_name
    if mode == 'api' and caller != 'odb-panel':
        raise PermissionError('not the panel transport')
    db = connect(STATE / 'state.db')
    try:
        if mode != 'api':
            verify_os_identity(db, caller, caller_uid)
        if mode == 'ticket':
            print(issue(db, caller, 'ticket', int(time.time())))
        elif mode in ('shell', 'files'):
            open_session(db, caller, mode)
        else:
            data = sys.stdin.buffer.read(16385)
            if len(data) > 16384:
                raise ValueError('invalid arguments')
            with CONFIG.open() as f:
                cfg = json.load(f)
            print(json.dumps(rpc(db, cfg, json.loads(data))))
    finally:
        db.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        syslog.syslog(syslog.LOG_WARNING, 'OpenDevBase failure: ' + type(exc).__name__)
        if sys.argv[1:] == ['api']:
            code = (403 if isinstance(exc, PermissionError) else 400 if isinstance(exc, (TypeError, ValueError, KeyError))
                    else 409 if isinstance(exc, (BlockingIOError, sqlite3.IntegrityError)) else 503)
            message = str(exc) if str(exc) in PUBLIC_ERRORS else 'request failed; check host services or retry'
            print(json.dumps({'code': code, 'error': message}))
        else:
            sys.exit('OpenDevBase: access or operation denied')
