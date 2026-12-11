import copy
import ipaddress
import urllib.error
import dns.rdata
import dns.rdatatype
import dns.rdataclass
from core import servers
from dnsops import _rrsets, _query, _good, api, referral


def records(site,base,p):
    zone=site['name']+'.'; result=copy.deepcopy(base)
    soa=next(r for r in result if r['type']=='SOA')['records'][0]
    fields=soa['content'].split(); fields[2]=str(int(fields[2])+1); soa['content']=' '.join(fields)
    def rr(name,kind,value):
        result.append({'name':name,'type':kind,'ttl':300,'records':[{'content':value,'disabled':False}]})
    def txt(s): return ' '.join('"'+s[i:i+200]+'"' for i in range(0,len(s),200))
    rr(zone,'MX','10 '+p['mx']+'.')
    rr(zone,'TXT',txt('v=spf1 ip4:'+str(ipaddress.IPv4Address(p['ip']))+' -all'))
    rr('odb1._domainkey.'+zone,'TXT',txt('v=DKIM1; k=rsa; p='+p['pub']))
    rr('_dmarc.'+zone,'TXT',txt('v=DMARC1; p=none'))
    return result


def canonical(kind,rd):
    return b''.join(rd.strings) if kind=='TXT' else rd.to_digestable()


def wire_check(cfg,desired):
    import dns.flags
    import dns.query
    for host in cfg['ns_ipv4']:
        for send in (dns.query.tcp,dns.query.udp):
            for rr in desired:
                kind=rr['type']; q=_query(rr['name'],kind); q.use_edns(edns=0,payload=1232)
                r=send(q,host,timeout=4)
                want=sorted(canonical(kind,dns.rdata.from_text('IN',kind,v['content'])) for v in rr['records'])
                answer=[rs for rs in r.answer if rs.name==q.question[0].name and rs.rdtype==q.question[0].rdtype and rs.rdclass==dns.rdataclass.IN]
                got=sorted(canonical(kind,v) for rs in answer for v in rs)
                if not _good(q,r) or not r.flags & dns.flags.AA or len(r.answer)!=1 or got!=want: raise ValueError('mail DNS publication pending')


def reconcile(site,cfg,profile,before_write=None,rows=()):
    referral(site,cfg)
    fq=site['name']+'.'; base=_rrsets(fq,servers(site,cfg['suffix']),cfg['suffix'],cfg['origin'])
    desired=records(site,base,profile)
    from dnsrecords import merge
    base,desired=merge(base,rows),merge(desired,rows)
    before,after=signature(base),signature(desired)
    def state(ep):
        z=api(ep,'/'+fq)    # a live mail domain must already have a verified base zone on each endpoint
        if z['name'].lower()!=fq or z['kind']!='Native' or z.get('dnssec'): raise ValueError('mail DNS conflict')
        current=signature(z['rrsets'])
        if current not in (before,after): raise ValueError('mail DNS conflict')
        return current
    todo=[ep for ep in cfg['dns'] if state(ep)==before]  # read BOTH before first mutation
    if before_write: before_write()
    changes=[{**rr,'changetype':'REPLACE'} for rr in desired if rr['type'] not in ('A','NS')]
    for ep in todo: api(ep,'/'+fq,{'rrsets':changes},method='PATCH')
    for ep in cfg['dns']:
        if state(ep)!=after: raise ValueError('mail DNS publication pending')
    wire_check(cfg,desired)


def signature(rrsets):
    return sorted((r['name'].lower(),r['type'],r['ttl'],sorted((v['disabled'],canonical(r['type'],dns.rdata.from_text('IN',r['type'],v['content']))) for v in r['records'])) for r in rrsets)
