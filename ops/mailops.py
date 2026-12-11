import fcntl
import ipaddress
import re
import time
from contextlib import contextmanager
from pathlib import Path
from core import owned,principal
from mailstore import ROOT,address,secret_hash,catalog,stage,finish,listing


def enabled(cfg): return cfg.get('mail_enabled') is True


def hostnames(cfg):
    suffix=cfg['suffix']; label=r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    if len(suffix)>244 or not re.fullmatch(label+r'(?:\.'+label+r')+',suffix): raise ValueError('invalid mail inventory')
    return 'mx.'+suffix,'https://webmail.'+suffix+'/'


def profile(db,site,cfg,keys):
    from mailkeys import public_key
    row=db.execute('SELECT mx,ip,pub FROM mail_intents WHERE site_id=?',(site['id'],)).fetchone()
    mx,_=hostnames(cfg); wanted={'mx':mx,'ip':str(ipaddress.IPv4Address(cfg['origin'])),
        'pub':public_key(keys/(site['name']+'.odb1.key'),row is None)}
    if row:
        if dict(row)!=wanted: raise RuntimeError('mail inventory changed; operator review required')
    else:
        with db: db.execute('INSERT INTO mail_intents VALUES(?,?,?,?)',(site['id'],wanted['mx'],wanted['ip'],wanted['pub']))
    return wanted


@contextmanager
def zone_lock(state,site):
    with (state/('zone-'+site['name']+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB); yield


def recipient_ready(addr):
    import subprocess
    def checked(*cmd):
        return subprocess.check_output(cmd,timeout=8,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,text=True).strip()
    for unit in ('postfix','dovecot','rspamd'):
        if checked('/usr/bin/systemctl','is-active',unit)!='active': raise RuntimeError('mail services unavailable')
    if checked('/usr/sbin/postmap','-q',addr,'sqlite:/etc/postfix/odb-addresses.cf')!=addr: raise RuntimeError('recipient map unavailable')
    local,domain=addr.split('@')
    if checked('/usr/bin/doveadm','user','-f','home',addr)!='/var/vmail/'+domain+'/'+local: raise RuntimeError('maildir unavailable')


def create_box(db,cfg,state,token,sid,local,password,root=ROOT):
    from dnsops import referral
    from maildns import reconcile
    from dnsrecords import stored
    def authorize():
        actor=principal(db,token,int(time.time())); s=owned(db,actor,sid)
        if not enabled(cfg): raise ValueError('mail is disabled')
        if not s['live']: raise ValueError('activate DNS first')
        return s
    s=authorize(); addr=address(local,s['name'])
    with zone_lock(state,s):
        s=authorize()
        referral(s,cfg)  # stale delegation must not even generate a key or intent
        digest=secret_hash(password)
        p=profile(db,s,cfg,root/'keys')
        with catalog(root) as mail:
            def prepare():
                authorize(); stage(mail,sid,s['name'],addr); recipient_ready(addr)
            reconcile(s,cfg,p,prepare,rows=stored(db,s['id']))
            # Serialize the last authorization check with role/session revocations.
            with db:
                db.execute('BEGIN IMMEDIATE'); authorize(); finish(mail,sid,addr,digest)
    return {'ok':True}


def recheck(db,site,cfg,root=ROOT):
    from dnsops import provision
    from maildns import reconcile
    from dnsrecords import converge, stored, zone
    if not enabled(cfg): raise ValueError('mail is disabled')
    with catalog(root) as mail:
        boxes=listing(mail,site['id'])
        if not boxes:
            # Intent without any staged recipient means no mail RRsets were
            # published. Keep the owner's records when rewriting the base zone.
            rows=stored(db,site['id'])
            if rows:
                converge(site,cfg,zone(site,cfg,rows),zone(site,cfg,rows))
            else:
                provision(site,cfg)
            return
        recipient_ready(boxes[0]['address'])
    reconcile(site,cfg,profile(db,site,cfg,root/'keys'),rows=stored(db,site['id']))


def account_page(db,cfg,actor,sid,root=ROOT):
    site=owned(db,actor,sid)
    if not enabled(cfg): return {'enabled':False,'url':None,'boxes':[]}
    _,url=hostnames(cfg)
    with catalog(root) as mail: return {'enabled':True,'url':url,'boxes':listing(mail,site['id'])}
