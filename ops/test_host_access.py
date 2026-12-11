import unittest
from core import connect
from access import session_argv, require_host_role


class HostBoundary(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO users VALUES('odb-ada','user')")

    def test_normal_shell_has_user_root_directory_and_no_privileges(self):
        args = session_argv(self.db, 'odb-ada', 'shell')
        for p in ['User=odb-ada','RootDirectory=/opt/opendevbase/runtime','NoNewPrivileges=yes','PrivateNetwork=yes']:
            self.assertIn(p, args)
        self.assertNotIn('host-session', args)

    def test_admin_session_rechecks_role_inside_tracked_unit(self):
        self.db.execute("UPDATE users SET role='admin'")
        args = session_argv(self.db,'odb-ada','files')
        self.assertIn('--slice=odbhost-odbada.slice', args)
        self.assertEqual(args[-3:], ['host-session', 'odb-ada', 'files'])
        self.db.execute("UPDATE users SET role='user'")
        with self.assertRaises(PermissionError): require_host_role(self.db,'odb-ada','files')
