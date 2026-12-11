"""Check the installed ticket and ssh policy in a disposable, rootless namespace.

unshare -Urnm --propagation private -- python3 ops/integration/os_lab.py
Uses real ssh-keygen/sshd and the broker; never uses or edits host accounts/keys.
"""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

OPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OPS))
from core import connect, redeem, principal, role


def main():
    uid_map = Path('/proc/self/uid_map').read_text().split()
    if (len(uid_map)!=3 or uid_map[0]!='0' or uid_map[1]=='0' or uid_map[2]!='1' or
            socket.if_nameindex()!=[(1,'lo')] or any(' shared:' in l for l in Path('/proc/self/mountinfo').read_text().splitlines())):
        raise SystemExit('Refusing: must run unprivileged inside a private user/net/mount namespace.')
    for dest in ['/etc','/run','/opt','/var/lib']:
        subprocess.run(['mount','-t','tmpfs','-o','size=16M','tmpfs',dest],check=True)
    # Only fresh test identities exist inside this namespace. No shadow hashes.
    Path('/etc/passwd').write_text('root:x:0:0:root:/root:/bin/sh\nsshd:x:100:100:sshd:/nonexistent:/bin/false\nodb-alice:x:1001:1001::/var/empty:/bin/sh\n')
    Path('/etc/group').write_text('root:x:0:\nsshd:x:100:\nodb-members:x:1001:odb-alice\n')
    Path('/etc/nsswitch.conf').write_text('passwd: files\ngroup: files\n')
    Path('/run/sshd').mkdir(); Path('/var/lib/opendevbase').mkdir(mode=0o700)
    install=Path('/opt/opendevbase/ops'); install.mkdir(parents=True)
    for name in ['core.py','accounts.py','access.py','broker.py']:
        shutil.copyfile(OPS/name,install/name)
    (install/'broker.py').chmod(0o755)
    # Test console wrapper precisely as sudo would invoke it: mapped UID 0
    # plus SUDO_UID=1001. The wrapper intentionally maps this *console* to root.
    ticket=subprocess.check_output(['sh',OPS/'odb-login'],text=True,env={**os.environ,'SUDO_UID':'1001'}).strip()
    db=connect('/var/lib/opendevbase/state.db'); now=int(time.time())
    session=redeem(db,ticket,now)
    assert principal(db,session,now)=='root' and role(db,'root')=='admin'
    try: redeem(db,ticket,now)
    except PermissionError: pass
    else: raise AssertionError('ticket reused')
    db.close()
    subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f','/run/server_key'],check=True)
    sshd=os.environ.get('SSHD','/usr/sbin/sshd')
    conf=Path('/run/sshd_config'); conf.write_text('HostKey /run/server_key\nInclude '+str(OPS/'60-opendevbase.conf')+'\n')
    subprocess.run([sshd,'-t','-f',conf],check=True)
    effective=subprocess.check_output([sshd,'-T','-f',conf,'-C','user=odb-alice,host=localhost,addr=127.0.0.1'],text=True).splitlines()
    for value in ['forcecommand /usr/local/sbin/odb-ssh','disableforwarding yes','authorizedkeysfile /etc/ssh/odb-keys/%u','authenticationmethods publickey']:
        assert value in effective,value
    denied=subprocess.run(['sh',OPS/'odb-ssh'],env={'SSH_ORIGINAL_COMMAND':'not-a-panel-command'},capture_output=True)
    assert denied.returncode != 0
    print('PASS: OS UID 0 console ticket authenticated root exactly once; real sshd resolved restricted tenant policy; non-panel SSH command rejected.')


if __name__=='__main__': main()
