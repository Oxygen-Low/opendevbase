"""Run on an authorized mail lab client. Prompts locally; never put passwords in argv."""
import getpass
import imaplib
import os
import smtplib
import ssl
import time
import uuid
from email.message import EmailMessage
import dkim

host=os.environ['MX']; a=os.environ['MAIL_A']; b=os.environ['MAIL_B']
assert a.split('@')[1]!=b.split('@')[1], 'use two separate owned lab domains'
pa=getpass.getpass('Mailbox A password: '); pb=getpass.getpass('Mailbox B password: ')
assert pa!=pb, 'use distinct temporary passwords'
context=ssl.create_default_context()

def inbox(user,pw):
    c=imaplib.IMAP4_SSL(host,993,ssl_context=context,timeout=10); c.login(user,pw)
    status,_=c.select('INBOX',readonly=True); assert status=='OK'; return c

def search(c,mid):
    c.noop(); status,ids=c.uid('search',None,'HEADER','Message-ID',mid); assert status=='OK'; return ids[0].split()

def smtp():
    s=smtplib.SMTP(host,587,timeout=15); s.ehlo(); s.starttls(context=context); s.ehlo(); return s

def deliver(src,pw,dst,dstpw):
    mid='<'+uuid.uuid4().hex+'@'+src.split('@')[1]+'>'
    m=EmailMessage(); m['From']=src; m['To']=dst; m['Message-ID']=mid; m['Subject']='OpenDevBase mail acceptance'; m.set_content('Disposable lab message.')
    with smtp() as s:
        s.login(src,pw); assert not s.send_message(m)
    with inbox(dst,dstpw) as c:
        for _ in range(30):
            ids=search(c,mid)
            if ids: break
            time.sleep(1)
        assert len(ids)==1, 'recipient did not get exactly one message'
        status,data=c.uid('fetch',ids[0],'(BODY.PEEK[])'); assert status=='OK'
        raw=next(item[1] for item in data if isinstance(item,tuple))
        assert dkim.verify(raw), 'DKIM signature did not verify against published selector'
        from email.parser import BytesParser
        sig=BytesParser().parsebytes(raw,headersonly=True)['DKIM-Signature']; assert sig
        tags=dict(v.strip().split('=',1) for v in str(sig).split(';') if '=' in v)
        assert tags['d'].lower()==src.split('@')[1].lower() and tags['s']=='odb1'
    with inbox(src,pw) as c: assert not search(c,mid), 'inboxes must be isolated'

deliver(a,pa,b,pb); deliver(b,pb,a,pa)
try:
    with inbox(b,pa): pass
except imaplib.IMAP4.error: pass
else: raise AssertionError('wrong mailbox credential was accepted')
print('PASS: TLS submission and IMAP both directions, distinct inboxes, tenant-aligned DKIM')
