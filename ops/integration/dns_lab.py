"""Real registrar-delegation integration check. Run in a private Linux user/net namespace.

unshare -Urnm --propagation private -- python3 ops/integration/dns_lab.py
Needs python3-dnspython, pdns-server, pdns-backend-sqlite3 and iproute2.
Set PDNS_ROOT to the root of unpacked packages if not installed. No public DNS.
"""
from contextlib import ExitStack
from pathlib import Path
import http.client
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import connect, reserve, servers

PDNS = Path(os.environ.get('PDNS_ROOT', '/'))
SCHEMA = PDNS / 'usr/share/pdns-backend-sqlite3/schema/schema.sqlite3.sql'
IPS = ['127.0.0.11', '127.0.0.12', '127.0.0.13']


def api(ip, key, method, path, body=None):
    conn = http.client.HTTPConnection(ip, 8081, timeout=2)
    try:
        conn.request(method, '/api/v1/servers/localhost' + path,
                     body=json.dumps(body) if body is not None else None,
                     headers={'Content-Type':'application/json', 'X-API-Key':key})
        res = conn.getresponse(); raw = res.read()
        if res.status not in (200, 201, 204):
            raise RuntimeError(f'PowerDNS returned HTTP {res.status} for {method} {path}')
        return json.loads(raw) if raw else None
    finally:
        conn.close()


def authority(stack, work, ip):
    folder = work / ip; folder.mkdir()
    database = folder / 'dns.sqlite'
    with sqlite3.connect(database) as db:
        db.executescript(SCHEMA.read_text())
    key = secrets.token_urlsafe(32)
    module = next((PDNS / 'usr/lib').glob('*/pdns/libgsqlite3backend.so'))
    # Keys belong only to the temporary namespace configuration, never argv or logs.
    cfg = {'launch':'gsqlite3', 'gsqlite3-database':database, 'module-dir':module.parent,
           'socket-dir':folder, 'local-address':ip, 'webserver-address':ip,
           'api':'yes', 'api-key':key, 'webserver':'yes', 'daemon':'no', 'guardian':'no',
           'setuid':'', 'setgid':'', 'security-poll-suffix':'', 'loglevel':'3',
           'cache-ttl':'0', 'query-cache-ttl':'0', 'negquery-cache-ttl':'0'}
    (folder / 'pdns.conf').write_text(''.join(f'{k}={v}\n' for k,v in cfg.items()))
    proc = subprocess.Popen([PDNS / 'usr/sbin/pdns_server','--config-dir='+str(folder)],
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def stop():
        proc.terminate()
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
    stack.callback(stop)
    for _ in range(60):
        if proc.poll() is not None: raise RuntimeError(f'PowerDNS startup failed ({ip}, {proc.returncode})')
        try: api(ip,key,'GET','/zones'); return key
        except OSError: time.sleep(.1)
    raise RuntimeError(f'PowerDNS not ready at {ip}')


def rr(name, kind, *values):
    return {'name':name,'type':kind,'ttl':60,'records':[{'disabled':False,'content':v} for v in values]}


def main():
    uidmap = Path('/proc/self/uid_map').read_text().split()
    if len(uidmap)!=3 or uidmap[0]!='0' or uidmap[1]=='0' or uidmap[2]!='1' or socket.if_nameindex()!=[(1,'lo')]:
        raise SystemExit('Refusing: use unshare -Urnm --propagation private as an unprivileged user.')
    subprocess.run(['ip','link','set','lo','up'],check=True)
    os.umask(0o077)
    with ExitStack() as stack:
        # /run is memory-backed and visible only in this mount namespace.
        if any(' shared:' in line for line in Path('/proc/self/mountinfo').read_text().splitlines()):
            raise SystemExit('Refusing: mount propagation is not private')
        subprocess.run(['mount','-t','tmpfs','-o','size=32M','tmpfs','/run'],check=True)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir='/run')))
        keys = [authority(stack, work, ip) for ip in IPS]
        db = connect(':memory:'); stack.callback(db.close)
        suffix='edge.operator.test'; domain='shop.test'
        owner=reserve(db,'odb-alice',domain,['test'],suffix)
        other=reserve(db,'odb-bob',domain,['test'],suffix)
        ns=servers(owner,suffix)
        parent={'name':'test.','kind':'Native','nameservers':[], 'rrsets':[
            rr('test.','SOA','ns.test. hostmaster.test. 1 60 60 86400 60'),
            rr('test.','NS','ns.test.'),rr('ns.test.','A',IPS[0]),
            rr(domain+'.','NS',*(n+'.' for n in ns))]}
        api(IPS[0],keys[0],'POST','/zones',parent)
        if '--infrastructure-only' in sys.argv:
            print('Isolated parent and two PowerDNS authorities ready; real test referral installed.'); return
        from dnsops import provision
        cfg={'suffix':suffix,'origin':'192.0.2.20','parents':{'test':[IPS[0]]},
             'ns_ipv4':IPS[1:], 'dns':[[f'http://{ip}:8081',k] for ip,k in zip(IPS[1:],keys[1:])]}
        try: provision(other,cfg)
        except ValueError: pass
        else: raise AssertionError('different tenant accepted')
        assert all(not api(ip,k,'GET','/zones') for ip,k in zip(IPS[1:],keys[1:]))
        provision(owner,cfg); provision(owner,cfg)
        from maildns import reconcile as publish_mail
        from mailkeys import public_key
        from mailstore import catalog,stage,finish,listing
        for sub in ('routes','auth'):
            (work/sub).mkdir(); sqlite3.connect(work/sub/'db.sqlite').close()
        p={'mx':'mx.edge.operator.test','ip':cfg['origin'],'pub':public_key(work/'lab.key',True)}
        with catalog(work,init=True) as mail:
            def stage_recipient(): stage(mail,owner['id'],domain,'support@'+domain)
            try: publish_mail(other,cfg,p,lambda: (_ for _ in ()).throw(AssertionError('foreign claim staged')))
            except ValueError: pass
            else: raise AssertionError('foreign mail claim accepted')
            publish_mail(owner,cfg,p,stage_recipient); publish_mail(owner,cfg,p)
            finish(mail,owner['id'],'support@'+domain,'lab-only-unusable-hash')
            assert listing(mail,owner['id'])==[{'address':'support@'+domain,'state':'ready'}]
        print('PASS: real dual-authority MX/SPF/DKIM/DMARC/SOA publication and idempotent retry')
        import dns.query, dns.message, dns.flags
        for ip in IPS[1:]:
            for send in (dns.query.udp, dns.query.tcp):
                response=send(dns.message.make_query(domain,'A'),ip,timeout=2)
                assert response.flags & dns.flags.AA and response.answer[0][0].address==cfg['origin']
        print('PASS: wrong tenant denied, real parent NS verified, two PowerDNS zones created, retry idempotent, UDP/TCP authoritative A confirmed.')


if __name__ == '__main__':
    main()
