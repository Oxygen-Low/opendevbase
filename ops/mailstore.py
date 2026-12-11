import re
import sqlite3
from pathlib import Path

ROOT = Path('/var/lib/odb-mail')

def address(local, domain):
    if not isinstance(local,str) or not local.isascii(): raise ValueError('invalid mailbox name')
    local=local.lower()
    if len(local)>64 or len(local)+len(domain)+1>254 or not re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*',local):
        raise ValueError('invalid mailbox name')
    return local+'@'+domain


def secret_hash(password):
    from argon2 import PasswordHasher
    from argon2.low_level import Type
    if not isinstance(password,str) or not re.fullmatch(r'[!-~]{16,128}',password):
        raise ValueError('use 16 to 128 visible ASCII characters')
    return '{ARGON2ID}'+PasswordHasher(time_cost=3,memory_cost=65536,parallelism=1,type=Type.ID).hash(password)


from contextlib import contextmanager

@contextmanager
def catalog(root=ROOT,init=False):
    routes=root/'routes/db.sqlite'; auth=root/'auth/db.sqlite'
    if not routes.is_file() or not auth.is_file(): raise RuntimeError('mail installation incomplete')
    db=sqlite3.connect(routes.as_uri()+'?mode=rw',uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    try:
        db.execute('ATTACH DATABASE ? AS auth',(auth.as_uri()+'?mode=rw',))
        if init:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS boxes(address TEXT PRIMARY KEY,site_id TEXT NOT NULL,domain TEXT NOT NULL,state TEXT NOT NULL CHECK(state IN ('pending','ready')));
              CREATE INDEX IF NOT EXISTS by_site ON boxes(site_id);
              CREATE INDEX IF NOT EXISTS by_domain ON boxes(domain);
              CREATE TABLE IF NOT EXISTS auth.creds(address TEXT PRIMARY KEY,password TEXT);
            """)
        for schema in ('main','auth'):
            if db.execute('PRAGMA '+schema+'.journal_mode').fetchone()[0]!='delete': raise RuntimeError('mail requires rollback journals')
        yield db
    finally: db.close()


def listing(db,sid):
    return [dict(r) for r in db.execute('SELECT address,state FROM boxes WHERE site_id=? ORDER BY address',(sid,))]


def stage(db,sid,domain,addr):
    with db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT site_id,state FROM boxes WHERE address=?',(addr,)).fetchone()
        if row:
            if row['site_id']!=sid or row['state']!='pending': raise ValueError('mailbox already exists')
            return
        if db.execute('SELECT count(*) FROM boxes WHERE site_id=?',(sid,)).fetchone()[0]>=25: raise ValueError('mailbox limit reached')
        db.execute('INSERT INTO boxes VALUES(?,?,?,?)',(addr,sid,domain,'pending'))
        db.execute('INSERT INTO auth.creds VALUES(?,NULL)',(addr,))


def finish(db,sid,addr,digest):
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("UPDATE boxes SET state='ready' WHERE site_id=? AND address=? AND state='pending'",(sid,addr)).rowcount!=1: raise ValueError('mailbox already exists')
        if db.execute('UPDATE auth.creds SET password=? WHERE address=? AND password IS NULL',(digest,addr)).rowcount!=1: raise RuntimeError('mail catalog mismatch')
