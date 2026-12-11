"""Domain and identity rules for the root-owned OpenDevBase database."""
import hashlib
import re
import secrets
import sqlite3
import uuid


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            name TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('user','admin'))
        );
        CREATE TABLE IF NOT EXISTS tokens (
            hash TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS tokens_by_name ON tokens(name);
        CREATE TABLE IF NOT EXISTS revocations(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS os_identities(name TEXT PRIMARY KEY, uid INTEGER UNIQUE);
        CREATE TABLE IF NOT EXISTS sites (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, owner TEXT NOT NULL,
            live INTEGER NOT NULL DEFAULT 0, release TEXT, UNIQUE(name, owner)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS one_live ON sites(name) WHERE live=1;
        CREATE TABLE IF NOT EXISTS mail_intents(site_id TEXT PRIMARY KEY, mx TEXT NOT NULL, ip TEXT NOT NULL, pub TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dns_records(
            id INTEGER PRIMARY KEY AUTOINCREMENT, site_id TEXT NOT NULL,
            name TEXT NOT NULL, type TEXT NOT NULL, content TEXT NOT NULL,
            ttl INTEGER NOT NULL, UNIQUE(site_id, name, type, content)
        );
        CREATE INDEX IF NOT EXISTS dns_records_by_site ON dns_records(site_id);
    """)
    return db


def role(db, name):
    if name == 'root':
        return 'admin'
    row = db.execute('SELECT role FROM users WHERE name=?', (name,)).fetchone()
    if not row:
        raise PermissionError('unknown account')
    return row['role']


def digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _mint(db, name, kind, now):
    value = secrets.token_urlsafe(32)
    ttl = {'ticket': 60, 'session': 8 * 3600}[kind]
    db.execute('INSERT INTO tokens VALUES(?,?,?,?)', (digest(value), name, kind, now + ttl))
    return value


def issue(db, name, kind, now):
    with db:
        db.execute('DELETE FROM tokens WHERE expires<=?', (now,))
        role(db, name)
        return _mint(db, name, kind, now)


def redeem(db, token, now):
    # Consume and replace in one transaction; demotion cannot slip between them.
    with db:
        row = db.execute("DELETE FROM tokens WHERE hash=? AND kind='ticket' AND expires>? RETURNING name",
                         (digest(token), now)).fetchone()
        if not row:
            raise PermissionError('invalid ticket')
        role(db, row['name'])
        return _mint(db, row['name'], 'session', now)


def principal(db, token, now):
    row = db.execute("SELECT name FROM tokens WHERE hash=? AND kind='session' AND expires>?",
                     (digest(token), now)).fetchone()
    if not row:
        raise PermissionError('sign in again')
    role(db, row['name'])
    return row['name']


def admin(db, actor):
    if role(db, actor) != 'admin':
        raise PermissionError('admin required')


def username(value):
    if (not isinstance(value, str) or value in ('root', 'odb-panel', 'odb-buildroot')
            or not re.fullmatch(r'odb-[a-z][a-z0-9]{0,19}', value)):
        raise ValueError('invalid managed username')
    return value


def change(db, actor, name, value):
    with db:
        if not db.in_transaction:
            db.execute('BEGIN IMMEDIATE')
        admin(db, actor)
        username(name)  # excludes root, service accounts and all unmanaged identities
        if value not in ('admin', 'user'):
            raise ValueError('invalid role')
        if value == 'admin' and db.execute('SELECT 1 FROM revocations WHERE name=?', (name,)).fetchone():
            raise ValueError('host session revocation pending')
        if db.execute('UPDATE users SET role=? WHERE name=?', (value, name)).rowcount != 1:
            raise ValueError('unknown managed account')
        db.execute('DELETE FROM tokens WHERE name=?', (name,))
        if value == 'user':
            db.execute('INSERT OR IGNORE INTO revocations VALUES(?)', (name,))


def reserve(db, owner, raw, parents, suffix):
    name = raw.lower() if isinstance(raw, str) else ''
    label, _, parent = name.partition('.')
    if (parent not in parents or len(name) > 253 or suffix == name or suffix.endswith('.' + name)
            or not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)):
        raise ValueError('choose a supported registrable domain')
    with db:
        db.execute('BEGIN IMMEDIATE')
        prior = db.execute('SELECT * FROM sites WHERE name=? AND owner=?', (name, owner)).fetchone()
        if prior:
            return dict(prior)
        if db.execute('SELECT count(*) FROM sites WHERE owner=?', (owner,)).fetchone()[0] >= 20:
            raise ValueError('20-site limit')
        sid = uuid.uuid4().hex
        db.execute('INSERT INTO sites(id,name,owner) VALUES(?,?,?)', (sid, name, owner))
    return owned(db, owner, sid)


def owned(db, actor, sid):
    row = db.execute('SELECT * FROM sites WHERE id=? AND owner=?', (sid, actor)).fetchone()
    if not row:
        raise PermissionError('not your site')
    return dict(row)


def servers(site, suffix):
    return [f"{site['id']}.{side}.{suffix}" for side in ('a', 'b')]


def matches(actual, expected):
    return {name.rstrip('.').lower() for name in actual} == set(expected)


def repo(value):
    if (not isinstance(value, str) or len(value) > 250 or not re.fullmatch(
            r'https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*', value)):
        raise ValueError('use a public github.com HTTPS repository')
    return value
