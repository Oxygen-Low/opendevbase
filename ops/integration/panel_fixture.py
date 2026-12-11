"""Test subprocess only; not installed with the broker. No Linux account/host operations."""
import json
import os
from pathlib import Path
import sys
import time

if os.geteuid() == 0:
    sys.exit('Run the integration test as an unprivileged user.')

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker import rpc
from core import connect, issue

path, action = sys.argv[1:]
os.umask(0o077)
db = connect(path)
try:
    if action == 'init':
        with db:
            db.execute("INSERT INTO users VALUES('odb-alice','user')")
        result = [issue(db,user,'ticket',int(time.time())) for user in ('root','odb-alice')]
    elif action == 'new-ticket':
        result = issue(db,'odb-alice','ticket',int(time.time()))
    elif action == 'rpc':
        request = json.load(sys.stdin)
        # Normal production authorization and SQLite transactions; only allow
        # pure DB operations in this test fixture, never host changes or shells.
        if request['op'] not in ('login','status','logout','add','role') or (
            request['op']=='role' and request['args']['role']!='admin'):
            raise ValueError('operation disabled in test fixture')
        result = rpc(db,{'suffix':'edge.operator.test','parents':['test']},request)
    else: raise ValueError('unknown test command')
except PermissionError as exc:
    result = {'code':403,'error':str(exc)}
finally:
    db.close()
print(json.dumps(result))
