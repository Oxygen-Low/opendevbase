import os
import socket
import socketserver
import subprocess
import tempfile
import threading
import unittest
import uuid

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

URL = 'https://github.com/org/site.git'
ORIGIN = '203.0.113.2'
RID = '9' * 32
OLD = '8' * 32
SITE = {'owner': 'odb-ada', 'name': 'mine.test', 'id': 'a' * 32, 'release': OLD, 'live': 1}


class Build(unittest.TestCase):
    def test_build_runs_unprivileged_in_limited_runtime(self):
        from deploy import build_args
        args = build_args('odb-ada', Path('/srv/example') / RID, URL, ORIGIN)
        for prop in ('User=odb-ada', 'RootDirectory=/opt/opendevbase/runtime', 'NoNewPrivileges=yes',
                     'RestrictNamespaces=yes', 'PrivateIPC=yes', 'PrivateUsers=yes', 'CapabilityBoundingSet=',
                     'RestrictAddressFamilies=AF_INET', 'IPAddressDeny=169.254.0.0/16',
                     'IPAddressDeny=203.0.113.2/32', 'ProtectSystem=strict', 'RuntimeMaxSec=180',
                     'SystemCallArchitectures=native', 'SystemCallErrorNumber=EPERM', 'BindPaths=/srv/example/' + RID + ':/app',
                     'InaccessiblePaths=/var/tmp', 'TemporaryFileSystem=/tmp:size=192M,nr_inodes=32768,mode=1777'):
            self.assertIn(prop, args)
        self.assertEqual(args[-1], URL)
        self.assertNotIn(URL, args[-3])
        self.assertNotIn('PrivateTmp=yes', args)
        self.assertLess(args[-3].index('ODB_CANARY_PORT'), args[-3].index('git -c'))
        with self.assertRaises(ValueError): build_args('root', Path('/srv/example') / RID, URL, ORIGIN)


class Prepare(unittest.TestCase):
    def setUp(self):
        import deploy as d
        self.d = d
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for key in ('BASE', 'MOUNTS'):
            path = base / key; path.mkdir()
            self.enterContext(patch.object(d, key, path))
        self.enterContext(patch('deploy._control_dir'))  # DrvFS cannot model Unix ownership/mode
        self.enterContext(patch('deploy._check_quota'))
        self.chown = self.enterContext(patch('deploy.os.chown'))
        self.enterContext(patch('deploy.pwd.getpwnam', return_value=SimpleNamespace(pw_uid=3001, pw_gid=3002)))

    def test_root_site_uses_dedicated_uid_and_new_mount_only_after_completion(self):
        with patch('deploy.run') as cmd:
            release = self.d.prepare({**SITE, 'owner': 'root'}, URL, ORIGIN)
        self.assertIn('User=odb-buildroot', cmd.call_args.args)
        self.assertEqual((self.d.MOUNTS / release).readlink(), self.d.BASE / 'root' / SITE['name'] / release)
        self.assertEqual(self.chown.call_args.args[1:], (3001, 3002))

    def test_failed_build_removes_only_a_confirmed_quiescent_tree(self):
        for status in ('inactive', 'active'):
            with self.subTest(status=status), patch('deploy.run', side_effect=RuntimeError('build failed')), patch('deploy._active_state', return_value=status):
                with self.assertRaises(RuntimeError): self.d.prepare(SITE, URL, ORIGIN)
                trees = list((self.d.BASE / SITE['owner'] / SITE['name']).iterdir())
                self.assertEqual(len(trees), 1 if status == 'active' else 0)
                self.assertFalse(list(self.d.MOUNTS.iterdir()))

    def test_bad_uid_or_missing_quota_cannot_run_the_build(self):
        with patch('deploy.run') as cmd:
            with patch('deploy.pwd.getpwnam', return_value=SimpleNamespace(pw_uid=0, pw_gid=0)), self.assertRaises(PermissionError):
                self.d.prepare(SITE, URL, ORIGIN)
            with patch('deploy._check_quota', side_effect=RuntimeError('quotas disabled')), self.assertRaises(RuntimeError):
                self.d.prepare(SITE, URL, ORIGIN)
            cmd.assert_not_called()


class Promotion(unittest.TestCase):
    def setUp(self):
        import deploy as d
        import core
        self.d = d
        self.db = core.connect(':memory:'); self.addCleanup(self.db.close)
        with self.db:
            self.db.execute('INSERT INTO sites(id,name,owner,live,release) VALUES(:id,:name,:owner,:live,:release)', SITE)
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for key in ('STATE', 'VHOSTS'):
            path = base / key; path.mkdir(); self.enterContext(patch.object(d, key, path))
        self.enterContext(patch('deploy._control_dir'))
        self.referral = self.enterContext(patch('deploy.referral'))
        self.build = self.enterContext(patch('deploy.prepare', return_value=RID))
        self.commands = self.enterContext(patch('deploy.run'))
        self.probe = self.enterContext(patch('deploy.probe'))
        self.retire = self.enterContext(patch('deploy.retire'))
        self.conf = d.VHOSTS / 'mine.test.caddy'
        self.old = f'mine.test {{\n reverse_proxy unix//run/odb-sites/{OLD}.sock\n}}\n'.encode()
        self.conf.write_bytes(self.old)

    def publish(self, actor='odb-ada'):
        return self.d.deploy(self.db, actor, SITE['id'], URL, {'origin': ORIGIN})

    def current(self): return self.db.execute('SELECT release FROM sites').fetchone()[0]

    def test_ownership_and_delegation_precede_build(self):
        with self.assertRaises(PermissionError): self.publish('odb-bob')
        with self.db: self.db.execute('UPDATE sites SET live=0')
        with self.assertRaisesRegex(ValueError, 'activate DNS first'): self.publish()
        self.referral.assert_not_called(); self.build.assert_not_called()

    def test_failed_health_keeps_committed_site_serving(self):
        self.probe.side_effect = RuntimeError('not healthy')
        with self.assertRaises(RuntimeError): self.publish()
        self.assertEqual(self.current(), OLD); self.assertEqual(self.conf.read_bytes(), self.old)
        self.assertEqual(self.retire.call_args.args[1], RID)
        self.assertFalse(any('reload' in c.args for c in self.commands.call_args_list))

    def test_healthy_candidate_only_committed_after_checked_reload(self):
        observed = []
        def run(*args):
            if 'reload' in args: observed.append((self.current(), RID.encode() in self.conf.read_bytes()))
        self.commands.side_effect = run
        self.assertEqual(self.publish(), {'release': RID, 'url': 'https://mine.test'})
        self.probe.assert_called_once(); self.assertEqual(observed, [(OLD, True)])
        self.assertEqual(self.current(), RID); self.assertEqual(self.retire.call_args.args[1], OLD)

    def test_reload_failure_restores_previous_before_retiring_candidate(self):
        seen = []
        def run(*args):
            if 'reload' in args:
                seen.append(self.conf.read_bytes());
                if len(seen) == 1: raise RuntimeError('bad reload')
        self.commands.side_effect = run
        with self.assertRaises(RuntimeError): self.publish()
        self.assertEqual(self.current(), OLD); self.assertEqual(seen[1], self.old)
        self.assertEqual(self.retire.call_args.args[1], RID)

    def test_unconfirmed_rollback_preserves_both_releases(self):
        def run(*args):
            if 'reload' in args: raise RuntimeError('reload down')
        self.commands.side_effect = run
        with self.assertRaisesRegex(RuntimeError, 'operator'): self.publish()
        self.retire.assert_not_called(); self.assertEqual(self.current(), OLD)

    def test_unrecognized_configuration_blocks_promotion_and_cleanup(self):
        self.conf.write_text('unrecognized operator configuration\n')
        with self.assertRaisesRegex(RuntimeError, 'operator'): self.publish()
        self.build.assert_not_called(); self.retire.assert_not_called()

    def test_cleanup_warning_does_not_report_a_committed_release_as_failed(self):
        self.retire.side_effect = RuntimeError('operator review')
        with patch('deploy.syslog.syslog') as audit:
            result = self.publish()
        self.assertEqual(result['release'], self.current()); self.assertEqual(self.current(), RID)
        self.assertIn('operator', result['warning']); audit.assert_called_once()

    def test_failed_database_update_restores_previous_and_discards_candidate(self):
        self.db.execute("CREATE TRIGGER unavailable BEFORE UPDATE ON sites BEGIN SELECT RAISE(ABORT, 'unavailable'); END")
        with self.assertRaisesRegex(Exception, 'unavailable'): self.publish()
        self.assertEqual(self.current(), OLD); self.assertEqual(self.conf.read_bytes(), self.old)
        self.assertEqual(sum('reload' in c.args for c in self.commands.call_args_list), 2)
        self.assertEqual(self.retire.call_args.args[1], RID)


class Probe(unittest.TestCase):
    def test_requires_completed_2xx_and_sends_the_real_host(self):
        from deploy import probe
        # Some test worktrees live on DrvFS, which cannot create filesystem Unix sockets.
        # Use Linux's private per-user runtime directory for this transient socket only.
        base = os.environ.get('XDG_RUNTIME_DIR', tempfile.gettempdir())
        path = Path(base) / ('odb-test-' + uuid.uuid4().hex + '.sock')
        self.addCleanup(path.unlink, missing_ok=True)
        seen = []
        class Reply(socketserver.StreamRequestHandler):
            def handle(self):
                self.rfile.readline()
                while (line := self.rfile.readline()) not in (b'\r\n', b''):
                    if line.lower().startswith(b'host:'): seen.append(line.split(b':', 1)[1].strip())
                self.wfile.write(self.server.response)
        with socketserver.UnixStreamServer(str(path), Reply) as server:
            t = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}); t.start()
            try:
                for status, length in ((302, 0), (503, 0), (200, 20), (200, 0)):
                    server.response = f'HTTP/1.1 {status} Test\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n'.encode()
                    with self.subTest(status=status, length=length):
                        if status == 200 and not length: probe(path, 'mine.test', attempts=1)
                        else:
                            with self.assertRaises(RuntimeError): probe(path, 'mine.test', attempts=1)
                self.assertEqual(seen, [b'mine.test'] * 4)
            finally: server.shutdown(); t.join()


class Retirement(unittest.TestCase):
    def test_inactive_unit_with_members_remaining_is_not_quiescent(self):
        import deploy as d
        with tempfile.TemporaryDirectory() as base, patch('deploy.CGROUPS', Path(base)), patch('deploy._property', side_effect=['inactive', '/some-unit'] * 2):
            group = Path(base) / 'some-unit'; group.mkdir()
            (group / 'cgroup.events').write_text('populated 1\nfrozen 0\n')
            self.assertNotEqual(d._active_state('some-unit'), 'inactive')
            (group / 'cgroup.events').write_text('populated 0\nfrozen 0\n')
            self.assertEqual(d._active_state('some-unit'), 'inactive')

    def test_foreign_mount_active_units_or_failed_stop_preserve_tree(self):
        import deploy as d
        with tempfile.TemporaryDirectory() as base, patch('deploy.BASE', Path(base) / 'sites'), patch('deploy.MOUNTS', Path(base) / 'links'), patch('deploy._control_dir'):
            tree = d.BASE / SITE['owner'] / SITE['name'] / RID
            tree.mkdir(parents=True); d.MOUNTS.mkdir(); link = d.MOUNTS / RID
            link.symlink_to(Path(base) / 'other')
            with patch('deploy.run') as cmd, self.assertRaisesRegex(RuntimeError, 'operator'):
                try: d.retire(SITE, RID)
                finally: cmd.assert_not_called()
            link.unlink(); link.symlink_to(tree)
            with patch('deploy.run', side_effect=RuntimeError('cannot stop')), self.assertRaises(RuntimeError): d.retire(SITE, RID)
            with patch('deploy.run'), patch('deploy._active_state', return_value='activating'), self.assertRaises(RuntimeError): d.retire(SITE, RID)
            self.assertTrue(link.is_symlink()); self.assertTrue(tree.is_dir())
            with patch('deploy.run'), patch('deploy._active_state', return_value='inactive'), patch('deploy._property', return_value='disabled'):
                d.retire(SITE, RID)
            self.assertFalse(link.is_symlink()); self.assertFalse(tree.exists())
