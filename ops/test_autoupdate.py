import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import autoupdate

ENV = {'PATH': '/usr/bin:/bin', 'GIT_CONFIG_NOSYSTEM': '1',
       'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@e', 'GIT_COMMITTER_NAME': 't',
       'GIT_COMMITTER_EMAIL': 't@e', 'GIT_TERMINAL_PROMPT': '0'}


def git(*args, cwd):
    subprocess.run(['git', *args], cwd=str(cwd), check=True, env={**os.environ, **ENV},
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Settings(unittest.TestCase):
    def test_disabled_without_a_repo(self):
        self.assertIsNone(autoupdate.settings({}))

    def test_source_must_be_public_github_https(self):
        for bad in ('git@github.com:o/r.git', 'https://user:pw@github.com/o/r',
                    'https://gitlab.com/o/r', 'https://github.com/o'):
            with self.subTest(url=bad), self.assertRaisesRegex(RuntimeError, 'operator'):
                autoupdate.settings({'update_repo': bad})

    def test_defaults_and_ref_validation(self):
        got = autoupdate.settings({'update_repo': 'https://github.com/o/r'})
        self.assertEqual((got['ref'], got['build']), ('main', True))
        self.assertEqual(got['checkout'], Path('/var/lib/opendevbase/release'))
        for bad in ('refs/../x', 'a b', ''):
            with self.subTest(ref=bad), self.assertRaisesRegex(RuntimeError, 'operator'):
                autoupdate.settings({'update_repo': 'https://github.com/o/r', 'update_ref': bad})


class Advance(unittest.TestCase):
    """A real bare 'remote' and two real clones; Git itself is not mocked."""

    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.remote, self.checkout, self.seed = base / 'remote.git', base / 'release', base / 'seed'
        git('init', '--bare', '--initial-branch=main', str(self.remote), cwd=base)
        git('clone', str(self.remote), str(self.seed), cwd=base)
        (self.seed / 'f').write_text('one\n')
        git('add', 'f', cwd=self.seed)
        git('commit', '-m', 'one', cwd=self.seed)
        git('push', 'origin', 'main', cwd=self.seed)
        git('clone', str(self.remote), str(self.checkout), cwd=base)

    def advance(self):
        return autoupdate.advance(self.checkout, str(self.remote), 'main')

    def push(self, text):
        (self.seed / 'f').write_text(text)
        git('add', 'f', cwd=self.seed)
        git('commit', '-m', text, cwd=self.seed)
        git('push', 'origin', 'main', cwd=self.seed)

    def head(self, repo=None):
        return subprocess.check_output(['git', '-C', str(repo or self.checkout),
                                        'rev-parse', 'HEAD'], text=True).strip()

    def test_up_to_date_is_a_noop(self):
        before = self.head()
        with patch.object(autoupdate, 'GIT_CONF', ()):
            self.assertIsNone(self.advance())
        self.assertEqual(self.head(), before)

    def test_fast_forward_moves_head_to_the_fetched_commit(self):
        self.push('two')
        expected = self.head(self.seed)
        before = self.head()
        with patch.object(autoupdate, 'GIT_CONF', ()):
            self.assertEqual(self.advance(), expected)
        self.assertNotEqual(self.head(), before)
        self.assertEqual(self.head(), expected)

    def test_diverged_history_is_refused_untouched(self):
        self.push('two')
        (self.checkout / 'local').write_text('local\n')
        git('add', 'local', cwd=self.checkout)
        git('commit', '-m', 'local', cwd=self.checkout)
        before = self.head()
        self.push('three')  # remote now diverges from the checkout
        with patch.object(autoupdate, 'GIT_CONF', ()):
            with self.assertRaisesRegex(RuntimeError, 'operator'):
                self.advance()
        self.assertEqual(self.head(), before)  # history was not rewritten

    def test_dirty_working_tree_is_refused(self):
        (self.checkout / 'f').write_text('edited\n')
        before = self.head()
        with patch.object(autoupdate, 'GIT_CONF', ()):
            with self.assertRaisesRegex(RuntimeError, 'operator'):
                self.advance()
        self.assertEqual(self.head(), before)

    def test_git_is_confined_to_public_https(self):
        for flag in ('protocol.allow=never', 'protocol.https.allow=always',
                     'core.hooksPath=/dev/null', 'http.followRedirects=false'):
            self.assertIn(flag, autoupdate.GIT_CONF)


if __name__ == '__main__':
    unittest.main()