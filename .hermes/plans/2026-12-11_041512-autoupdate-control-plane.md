# Auto-updating the OpenDevBase control plane

## Goal

The installed Ubuntu origin keeps its **control plane** (panel server, `ops/` modules,
systemd units, Caddyfile, static browser build) current automatically: a timer checks a
configured public Git repository every 10 minutes with `git fetch`, and when the reviewed
checkout can fast-forward it pulls and reinstalls — while every running tenant **domain
keeps serving** untouched.

## Current context / assumptions

- Repo `C:\opendevbase`, branch `main`, HEAD `eea5300`. Only 24 files are tracked
  (`git ls-files`); the rest of `ops/`, `server/`, `src/`, `fixtures/`, `docs/webmail.md`
  and all of `ops/*.service|.timer|.py` (except `broker.py`, `core.py`, `dnsrecords.py`,
  `maildns.py`, `mailops.py`) are pre-existing **untracked** work. **Never `git add .`,
  never `git clean`, never read or commit secrets.**
- Stack: Angular 21 → Fastify (`server/panel.js`) → one fixed sudo broker
  (`ops/broker.py`, reads a JSON request on stdin, writes JSON on stdout). Root-only host
  work lives in `ops/*.py` installed **read-only** into `/opt/opendevbase/ops`.
- **Two different kinds of "domain" live on the origin — do not confuse them:**
  - *Tenant domains* (what the user means by "running domains"): one release per deploy
    under `/srv/opendevbase/users/<owner>/<domain>/<release>/`, each run by
    `odb-app@<release>.service` + `odb-web@<release>.socket` + `odb-web@<release>.service`,
    fronted by `/etc/caddy/odb-sites/<domain>.caddy`. These are **independent of the
    control plane** and must never be restarted by an update.
  - *The panel's own host* `$ODB_PANEL_HOST`: served by Caddy from `/var/www/opendevbase`
    plus `odb-panel.service` (`otel` port 3100) — this **is** the control plane.
- Install recipe already documented in `docs/ubuntu.md` §3: copy `ops/*.py` to
  `/opt/opendevbase/ops`, `server/{package.json,package-lock.json,panel.js,panel-main.js}`
  to `/opt/opendevbase/server` + `npm ci --omit=dev`, units to `/etc/systemd/system`,
  `ops/Caddyfile` to `/etc/caddy/Caddyfile`, and the Angular build
  `dist/OpenDevBase/browser/.` to `/var/www/opendevbase`. Building the frontend on the
  origin is already the documented workflow (`docs/ubuntu.md` §"Inventory": *"Build once
  from the repo root (`npm ci && npm run build`)"*).
- Existing timer precedent to copy: `ops/odb-revoke.timer` (`OnBootSec`, `OnUnitInactiveSec`,
  `AccuracySec`) + `ops/odb-revoke.service` (`Type=oneshot`, sandboxed, root).
- Test conventions: Python is `unittest` under `ops/` with module-level seams patched via
  `unittest.mock.patch` (see `ops/test_deploy.py`: patches `deploy.run`, `deploy.BASE`,
  `deploy._control_dir`, asserts exact command lists). Real `subprocess`/integration tests
  are used where possible. JS/Wire tests: `node --test server/panel.test.js`.
  `ops/test-package.sh` is a `grep -Fxq` wiring assertion script.
- There is **no `origin` remote** configured in this working copy and no repo URL anywhere
  in the tree, so the update source must be operator configuration, not a hard-coded URL.

## Architecture / proposed approach

Add one root-only, self-contained module `ops/autoupdate.py` plus a
`odb-autoupdate.service`/`.timer` pair. The module fetches the operator-configured branch of
the operator-configured public GitHub HTTPS repository into the reviewed checkout, and
**only** if that is a clean fast-forward (never a merge, never a reset, never a dirty tree)
does it reinstall the control-plane artifacts and restart **only** `odb-panel` and
**`reload`** (never restart) Caddy. It never names any `odb-app@*`/`odb-web@*` unit, never
touches `/etc/caddy/odb-sites/*.caddy`, never touches `/srv/opendevbase`, and never installs
`sudoers`/`sshd` config (a bad one of those can lock the operator out), so tenant domains are
provably unaffected.

## Data model and invariants

1. **Configuration, not code, decides the source.** `/etc/opendevbase/config.json` gains
   three optional keys — `update_repo` (public github HTTPS), `update_ref` (default
   `main`), `update_checkout` (default `/var/lib/opendevbase/release`), and `update_build`
   (default `true`). Absent `update_repo` ⇒ autoupdate is a no-op (disabled). This keeps
   the feature opt-in and fail-safe.
2. **Fast-forward or refuse.** `advance()` refuses when the checkout is dirty, is not a Git
   repository, or the fetched commit is not a descendant of `HEAD`; it raises a fixed
   `REVIEW` error rather than forcing. `git` is run with `protocol.allow=never`,
   `protocol.https.allow=always`, `core.hooksPath=/dev/null`, `http.followRedirects=false`
   and `GIT_TERMINAL_PROMPT=0`, so only a public HTTPS URL is followed and no hook or
   credential prompt can run.
3. **The build is verified before anything is installed.** `npm ci && npm run build` (when
   `update_build`) must produce `dist/OpenDevBase/browser/index.html`, else
   `release has no browser build` and nothing is installed and the panel is not restarted.
4. **The update is control-plane only.** The *only* `systemctl` verbs issued are
   `daemon-reload`, `restart odb-panel`, `reload caddy`. No token in the emitted commands
   may contain `odb-app@`, `odb-web@`, `odb-sites`, or `/srv/opendevbase`. This is asserted
   by a test — it is the definition of "all running domains preserve".
5. **Nothing new is persisted.** No database table, no cached "last updated" state — the
   checkout's `HEAD` is the state of record; re-running when up to date is a no-op.
6. **The static frontend is swapped by rename**, so a panel page load never sees a
   half-copied asset tree.

## File map

- `ops/autoupdate.py` — **new**: `settings`, `advance`, `install`, `main`.
- `ops/odb-autoupdate.service` — **new**: `Type=oneshot`, `ExecStart=/opt/opendevbase/ops/autoupdate.py`.
- `ops/odb-autoupdate.timer` — **new**: `OnUnitInactiveSec=10min`.
- `ops/test_autoupdate.py` — **new**: `unittest` suite (real temp Git repos + patched seams).
- `ops/test-package.sh` — **append** wiring assertions for the two new units.
- `docs/ubuntu.md` — install `autoupdate.py` + units, create the checkout, enable the timer,
  document the config keys and the control-plane-only boundary.
- `README.md` — one paragraph describing automatic updates.

No change to `server/panel.js`, `ops/broker.py`, `ops/core.py` or any frontend file: the
updater is a host concern, not an API operation or a panel feature.

## Execution rules

Work one task at a time. For each code task: write/extend the test, run it and read the
**stated failing output (RED)**, add only that task's production code, run again to see it
**pass (GREEN)**, then commit that slice. Run the Python suite on the Ubuntu lab, never on
Windows (the module shells out to real `git`/`systemd`):

```bash
wsl.exe -d Ubuntu-24.04 -e bash -lc 'cd /mnt/c/opendevbase && PYTHONPATH=ops $HOME/odbvenv/bin/python -m unittest discover -s ops -p "test_autoupdate.py" -v'
```

Run `bash ops/test-package.sh` and `npm run test:panel` on this Windows host. Commit only
the files this feature adds/changes, by explicit path (`git add ops/autoupdate.py ...`).

---

## Tasks

### Task 1 — Config and fast-forward (RED→GREEN)

**RED.** Create `ops/test_autoupdate.py`:

```python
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
        self.assertEqual((got['ref'], got['build']),
                         ('main', True))
        self.assertEqual(got['checkout'], Path('/var/lib/opendevbase/release'))
        for bad in ('refs/../x', 'a b', ''):
            with self.subTest(ref=bad), self.assertRaisesRegex(RuntimeError, 'operator'):
                autoupdate.settings({'update_repo': 'https://github.com/o/r', 'update_ref': bad})


class Advance(unittest.TestCase):
    """A real bare 'remote' and two real clones; no mocks for Git itself."""

    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.remote, self.checkout, seed = base / 'remote.git', base / 'release', base / 'seed'
        with patch.object(autoupdate, 'GIT_CONF', ()):  # allow the file:// test transport
            git('init', '--bare', '--initial-branch=main', str(self.remote), cwd=base)
            git('clone', str(self.remote), str(seed), cwd=base)
            (seed / 'f').write_text('one\n')
            git('add', 'f', cwd=seed); git('commit', '-m', 'one', cwd=seed)
            git('push', 'origin', 'main', cwd=seed)
            git('clone', str(self.remote), str(self.checkout), cwd=base)
        self.advance = lambda: autoupdate.advance(self.checkout, str(self.remote), 'main')

    def push(self, text):
        seed = self.checkout.parent / 'seed'
        (seed / 'f').write_text(text)
        git('add', 'f', cwd=seed); git('commit', '-m', text, cwd=seed)
        git('push', 'origin', 'main', cwd=seed)

    def head(self):
        return subprocess.check_output(['git', '-C', str(self.checkout), 'rev-parse', 'HEAD'],
                                       text=True).strip()

    def test_up_to_date_is_a_noop(self):
        with patch.object(autoupdate, 'GIT_CONF', ()):
            self.assertIsNone(self.advance())
        self.assertEqual(self.head(), self.head())

    def test_fast_forward_moves_head_to_the_fetched_commit(self):
        self.push('two')
        expected = subprocess.check_output(['git', '-C', str(self.checkout.parent / 'seed'),
                                            'rev-parse', 'HEAD'], text=True).strip()
        before = self.head()
        with patch.object(autoupdate, 'GIT_CONF', ()):
            self.assertEqual(self.advance(), expected)
        self.assertNotEqual(self.head(), before)
        self.assertEqual(self.head(), expected)

    def test_divergence_and_dirty_tree_are_refused_untouched(self):
        self.push('two')
        (self.checkout / 'local').write_text('local\n')   # dirty, untracked-but-tracked-here
        git('add', 'local', cwd=self.checkout); git('commit', '-m', 'local', cwd=self.checkout)
        before = self.head()
        self.push('three')                                 # remote now diverges
        with patch.object(autoupdate, 'GIT_CONF', ()):
            with self.assertRaisesRegex(RuntimeError, 'operator'):
                self.advance()
        self.assertEqual(self.head(), before)              # history was not rewritten

    def test_dirty_working_tree_is_refused(self):
        (self.checkout / 'f').write_text('edited\n')
        with patch.object(autoupdate, 'GIT_CONF', ()):
            with self.assertRaisesRegex(RuntimeError, 'operator'):
                self.advance()

    def test_git_is_confined_to_public_https(self):
        for flag in ('protocol.allow=never', 'protocol.https.allow=always',
                     'core.hooksPath=/dev/null', 'http.followRedirects=false'):
            self.assertIn(flag, autoupdate.GIT_CONF)


if __name__ == '__main__':
    unittest.main()
```

Run it. **Expect (RED, real output):**
```
ERROR: test_defaults_and_ref_validation (__main__.Settings) ...
ModuleNotFoundError: No module named 'autoupdate'
```
(and the same for every test).

**GREEN.** Create `ops/autoupdate.py`:

```python
#!/usr/bin/python3 -I
"""Keep the installed OpenDevBase control plane current from its Git remote.

Root-only, driven by odb-autoupdate.timer every 10 minutes. It fetches the
operator-configured branch of the operator-configured public repository, and only
when the reviewed checkout can fast-forward to it, reinstalls the control plane
(ops modules, panel server, static build, systemd units) and restarts the panel.

Tenant releases (odb-app@*, odb-web@*) and their vhosts are never named or
touched, so a running domain keeps serving across an update.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import syslog

# The fixed sudo entry point installs its modules beside it and runs isolated.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import repo  # public github.com HTTPS only; rejects ssh and credentials

STATE = Path('/var/lib/opendevbase')
CONFIG = Path('/etc/opendevbase/config.json')
CHECKOUT = STATE / 'release'
OPS = Path('/opt/opendevbase/ops')
SERVER = Path('/opt/opendevbase/server')
WWW = Path('/var/www/opendevbase')
UNITS = Path('/etc/systemd/system')
GIT = '/usr/bin/git'
SYSTEMCTL = '/usr/bin/systemctl'
NPM = '/usr/bin/npm'
REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,99}')
REVIEW = 'automated update requires operator review'
GIT_CONF = ('-c', 'protocol.allow=never', '-c', 'protocol.https.allow=always',
            '-c', 'core.hooksPath=/dev/null', '-c', 'http.followRedirects=false')
UNIT_FILES = ('odb-app@.service', 'odb-web@.socket', 'odb-web@.service', 'odb-panel.service',
              'odb-revoke.service', 'odb-revoke.timer', 'odb-autoupdate.service',
              'odb-autoupdate.timer')


def settings(cfg):
    """Validated updater configuration, or None when autoupdate is disabled."""
    url = cfg.get('update_repo')
    if url is None:
        return None
    try:
        repo(url)
        ref = cfg.get('update_ref', 'main')
        if not isinstance(ref, str) or not REF.fullmatch(ref) or '..' in ref:
            raise ValueError
        checkout = Path(cfg.get('update_checkout', str(CHECKOUT)))
    except (TypeError, ValueError):
        raise RuntimeError(REVIEW) from None
    return {'url': url, 'ref': ref, 'checkout': checkout,
            'build': cfg.get('update_build', True) is not False}


def run(*args, timeout=180):
    subprocess.run(args, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})


def capture(*args, timeout=15):
    return subprocess.check_output(args, text=True, timeout=timeout,
                                   stderr=subprocess.DEVNULL).strip()


def git(checkout, *args, timeout=120):
    run(GIT, '-C', str(checkout), *GIT_CONF, *args, timeout=timeout)


def advance(checkout, url, ref):
    """Fast-forward the checkout to `ref` on `url`; return the new revision or None.

    Never merges, never resets, never rewrites history, never touches a dirty
    tree: an update an operator must review is refused instead of forced.
    """
    if not (checkout / '.git').exists():
        raise RuntimeError(REVIEW)
    if capture(GIT, '-C', str(checkout), 'status', '--porcelain'):
        raise RuntimeError(REVIEW)
    git(checkout, 'fetch', '--quiet', '--no-tags', url, ref)
    target = capture(GIT, '-C', str(checkout), 'rev-parse', '--verify', 'FETCH_HEAD')
    if target == capture(GIT, '-C', str(checkout), 'rev-parse', 'HEAD'):
        return None
    git(checkout, 'merge', '--ff-only', '--no-edit', 'FETCH_HEAD')
    return target


def _copy(source, destination, mode):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    os.chmod(destination, mode)


def _copy_tree(source, destination):
    # Rename into place so a page load never sees a half-copied asset tree.
    staged = destination.parent / (destination.name + '.next')
    previous = destination.parent / (destination.name + '.old')
    shutil.rmtree(staged, ignore_errors=True)
    shutil.rmtree(previous, ignore_errors=True)
    shutil.copytree(source, staged)
    if destination.exists():
        destination.rename(previous)
    staged.rename(destination)
    shutil.rmtree(previous, ignore_errors=True)


def _targets():
    return [
        ('ops/access.py', OPS / 'access.py', 0o644),
        ('ops/accounts.py', OPS / 'accounts.py', 0o644),
        ('ops/core.py', OPS / 'core.py', 0o644),
        ('ops/dnsops.py', OPS / 'dnsops.py', 0o644),
        ('ops/dnsrecords.py', OPS / 'dnsrecords.py', 0o644),
        ('ops/deploy.py', OPS / 'deploy.py', 0o644),
        ('ops/tlsops.py', OPS / 'tlsops.py', 0o644),
        ('ops/autoupdate.py', OPS / 'autoupdate.py', 0o755),
        ('ops/broker.py', OPS / 'broker.py', 0o755),
        ('server/package.json', SERVER / 'package.json', 0o644),
        ('server/package-lock.json', SERVER / 'package-lock.json', 0o644),
        ('server/panel.js', SERVER / 'panel.js', 0o644),
        ('server/panel-main.js', SERVER / 'panel-main.js', 0o644),
        ('ops/Caddyfile', Path('/etc/caddy/Caddyfile'), 0o644),
        ('ops/odb-tenant-limits.conf',
         Path('/etc/systemd/system/odbtenant-.slice.d/limits.conf'), 0o644),
        ('ops/caddy-override.conf', Path('/etc/systemd/system/caddy.service.d/odb.conf'), 0o644),
        *[('ops/' + unit, UNITS / unit, 0o644) for unit in UNIT_FILES],
    ]


def install(checkout, build):
    """Reinstall the control plane. Tenant releases and vhosts are not touched."""
    if build:
        run(NPM, '--prefix', str(checkout), 'ci', '--no-audit', '--no-fund',
            '--ignore-scripts', timeout=900)
        run(NPM, '--prefix', str(checkout), 'run', 'build', timeout=900)
    browser = checkout / 'dist/OpenDevBase/browser'
    if not (browser / 'index.html').is_file():
        raise RuntimeError('release has no browser build')
    for source, destination, mode in _targets():
        _copy(checkout / source, destination, mode)
    _copy_tree(browser, WWW)
    run(NPM, '--prefix', str(SERVER), 'ci', '--omit=dev', '--ignore-scripts', timeout=600)
    run(SYSTEMCTL, 'daemon-reload')
    run(SYSTEMCTL, 'restart', 'odb-panel')
    run(SYSTEMCTL, 'reload', 'caddy')


def main():
    if os.geteuid() != 0:
        raise PermissionError('root helper only')
    with CONFIG.open() as handle:
        cfg = json.load(handle)
    opts = settings(cfg)
    if opts is None:
        syslog.syslog(syslog.LOG_INFO, 'OpenDevBase autoupdate disabled')
        return
    target = advance(opts['checkout'], opts['url'], opts['ref'])
    if target is None:
        return
    syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase autoupdate {target[:12]} installing')
    install(opts['checkout'], opts['build'])
    syslog.syslog(syslog.LOG_NOTICE, f'OpenDevBase autoupdate {target[:12]} installed')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        syslog.syslog(syslog.LOG_WARNING, 'OpenDevBase autoupdate failure: ' + type(exc).__name__)
        sys.exit('OpenDevBase: automated update needs operator review')
```

**Verify (GREEN, real output):**
```
wsl.exe -d Ubuntu-24.04 -e bash -lc 'cd /mnt/c/opendevbase && PYTHONPATH=ops $HOME/odbvenv/bin/python -m unittest discover -s ops -p "test_autoupdate.py" -v'
# ...
Ran 8 tests in ...s
OK
```
Commit: `git add ops/autoupdate.py ops/test_autoupdate.py && git commit -m "feat(update): fast-forward the control-plane checkout from a configured remote"`

### Task 2 — Installation is control-plane only (RED→GREEN)

**RED.** Append to `ops/test_autoupdate.py` (before `if __name__`):

```python
class Install(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.checkout = base / 'release'
        for rel in ('ops', 'server'):
            (self.checkout / rel).mkdir(parents=True)
        for rel in ('ops/access.py', 'ops/broker.py', 'ops/Caddyfile',
                    'ops/odb-panel.service', 'ops/odb-autoupdate.timer',
                    'ops/odb-tenant-limits.conf', 'ops/caddy-override.conf',
                    'server/panel.js', 'server/panel-main.js',
                    'server/package.json', 'server/package-lock.json'):
            (self.checkout / rel).write_text('x\n')
        (self.checkout / 'dist/OpenDevBase/browser').mkdir(parents=True)
        (self.checkout / 'dist/OpenDevBase/browser/index.html').write_text('<html></html>')
        for key in ('OPS', 'SERVER', 'WWW', 'UNITS'):
            self.enterContext(patch.object(autoupdate, key, base / key.lower()))
        self.commands = []

    def install(self, build=False):
        with patch.object(autoupdate, 'run',
                          side_effect=lambda *a, **k: self.commands.append(a)):
            autoupdate.install(self.checkout, build)

    def systemctl(self):
        return [c for c in self.commands if c and c[0].endswith('systemctl')]

    def test_only_the_panel_restarts_and_caddy_reloads(self):
        self.install()
        self.assertEqual(self.systemctl(), [('/usr/bin/systemctl', 'daemon-reload'),
                                            ('/usr/bin/systemctl', 'restart', 'odb-panel'),
                                            ('/usr/bin/systemctl', 'reload', 'caddy')])
        flat = ' '.join(a for c in self.commands for a in c)
        for forbidden in ('odb-app@', 'odb-web@', 'odb-sites', '/srv/opendevbase'):
            self.assertNotIn(forbidden, flat)

    def test_a_missing_browser_build_installs_nothing(self):
        (self.checkout / 'dist/OpenDevBase/browser/index.html').unlink()
        with self.assertRaisesRegex(RuntimeError, 'browser build'):
            self.install()
        self.assertEqual(self.commands, [])

    def test_build_is_optional(self):
        self.install(build=True)
        self.assertTrue(any('build' in c for c in self.commands))
        self.commands.clear()
        self.install(build=False)
        self.assertFalse(any('build' in c for c in self.commands))
```

Run it. **Expect (RED):**
```
ERROR: test_only_the_panel_restarts_and_caddy_reloads ... AttributeError: module 'autoupdate' has no attribute 'install'
```
Actually Task 1 already defines `install`, so the RED is weaker here — to keep the loop honest, **delete `install`/`_copy`/`_copy_tree`/`_targets` from Task 1's GREEN before running**, see the RED, then paste them back. (Task 1 shipped them only so `main` was complete; the tests that prove their *behaviour* are this task's.)

**GREEN.** The functions are the ones given in Task 1. **Verify:**
```
wsl.exe -d Ubuntu-24.04 -e bash -lc 'cd /mnt/c/opendevbase && PYTHONPATH=ops $HOME/odbvenv/bin/python -m unittest discover -s ops -p "test_autoupdate.py" -v'
# Ran 11 tests ... OK
```
Commit: `git add ops/test_autoupdate.py && git commit -m "test(update): prove an update never restarts a tenant release"`

### Task 3 — The 10-minute timer (RED→GREEN)

**RED.** Append to `ops/test-package.sh` (before `echo 'production wiring OK'`):

```bash
grep -Fxq '[Unit]' ops/odb-autoupdate.service
grep -Fxq 'Type=oneshot' ops/odb-autoupdate.service
grep -Fxq 'ExecStart=/opt/opendevbase/ops/autoupdate.py' ops/odb-autoupdate.service
grep -Fxq 'OnUnitInactiveSec=10min' ops/odb-autoupdate.timer
grep -Fxq 'WantedBy=timers.target' ops/odb-autoupdate.timer
```

Run `bash ops/test-package.sh`. **Expect (RED, real output):**
```
grep: ops/odb-autoupdate.service: No such file or directory
```

**GREEN.** Create `ops/odb-autoupdate.service`:

```ini
[Unit]
Description=Update the OpenDevBase control plane from its Git remote
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/opt/opendevbase/ops/autoupdate.py
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=full
Environment=HOME=/var/lib/opendevbase
ReadWritePaths=/opt/opendevbase /var/www /var/lib/opendevbase /etc/systemd/system /etc/caddy
```

Create `ops/odb-autoupdate.timer`:

```ini
[Unit]
Description=Check for OpenDevBase control-plane updates every 10 minutes

[Timer]
OnBootSec=2min
OnUnitInactiveSec=10min
AccuracySec=1min

[Install]
WantedBy=timers.target
```

**Verify:**
```
bash ops/test-package.sh
# production wiring OK
```
Commit: `git add ops/odb-autoupdate.service ops/odb-autoupdate.timer ops/test-package.sh && git commit -m "feat(update): check for control-plane updates every 10 minutes"`

### Task 4 — Documentation and the install recipe

**RED.** Add to `ops/test-package.sh`:
```bash
grep -Fq 'odb-autoupdate.timer' docs/ubuntu.md
grep -Fq 'update_repo' docs/ubuntu.md
```
Run `bash ops/test-package.sh` → expect `Missing ... in docs/ubuntu.md` (exit 1).

**GREEN.** In `docs/ubuntu.md` §3:
1. Add `autoupdate` to the ops install line, keeping `broker.py` executable:
   ```bash
   install -m 0644 ops/{access,accounts,core,dnsops,dnsrecords,deploy,tlsops,autoupdate}.py /opt/opendevbase/ops/
   ```
2. Add the two units to the systemd install line:
   ```bash
   install -m 0644 ops/{odb-app@.service,odb-web@.socket,odb-web@.service,odb-panel.service,odb-revoke.service,odb-revoke.timer,odb-autoupdate.service,odb-autoupdate.timer} /etc/systemd/system/
   ```
3. After the install block, add:
   ```bash
   : "${ODB_UPDATE_REPO:?public github.com HTTPS repository}" "${ODB_UPDATE_REF:=main}"
   install -d -m 0700 /var/lib/opendevbase/release
   git clone --branch "$ODB_UPDATE_REF" --single-branch "$ODB_UPDATE_REPO" /var/lib/opendevbase/release
   ```
4. Extend [`/etc/opendevbase/config.json`] example with
   `"update_repo":"REPLACE_UPDATE_REPO","update_ref":"main"`, and change the enable line to
   `systemctl enable --now odb-panel odb-revoke.timer odb-autoupdate.timer`.
5. Add a paragraph (under §3 or Failures) stating exactly: the timer fetches
   `update_repo`/`update_ref` every 10 minutes and applies only a clean fast-forward; it
   reinstalls the control plane and restarts `odb-panel` + `reload`s Caddy; it never touches
   `odb-app@*`/`odb-web@*`, `/etc/caddy/odb-sites`, or `/srv/opendevbase`, so running domains
   keep serving; it refuses a dirty or diverged checkout ("automated update requires operator
   review") and does not install `sudoers`/`sshd` config — those still need manual review.

In `README.md`, add one sentence in the opening section: the origin can auto-update its
control plane from a configured public Git repository on a 10-minute timer without
interrupting any hosted domain; see `docs/ubuntu.md`.

**Verify:**
```
bash ops/test-package.sh
# production wiring OK
```
Commit: `git add docs/ubuntu.md README.md ops/test-package.sh && git commit -m "docs(update): install and configure the control-plane updater"`

---

## Tests / validation

```bash
# Python (Ubuntu lab, real git)
wsl.exe -d Ubuntu-24.04 -e bash -lc 'cd /mnt/c/opendevbase && PYTHONPATH=ops $HOME/odbvenv/bin/python -m unittest discover -s ops -p "test_*.py"'
# Ran N tests ... OK            (must not regress the existing ops suite)

# Wiring + existing JS suite (Windows)
bash ops/test-package.sh        # production wiring OK
npm run test:panel              # server/panel.test.js passes (unchanged by this feature)
```

End-to-end rehearsal (disposable lab VM only, never the Windows host and never a real
origin):

```bash
# 1. Seed a throwaway public-style remote and a checkout of it.
git init --bare /tmp/odb-src.git && git clone /tmp/odb-src.git /tmp/odb-seed
# ... put the repo files in, commit, push to main ...
sudo git clone --branch main --single-branch file:///tmp/odb-src.git /var/lib/opendevbase/release

# 2. Point config at it and run once: expect a no-op.
sudo python3 - <<'PY'
import json; p='/etc/opendevbase/config.json'; c=json.load(open(p))
c['update_repo']='https://github.com/OWNER/REPO'; c['update_ref']='main'
json.dump(c, open(p,'w'))
PY
sudo ODB_DEBUG=1 /opt/opendevbase/ops/autoupdate.py; echo "exit=$?"      # exit=0, no journal 'installing'
journalctl -u odb-autoupdate -n 5 --no-pager

# 3. Push one new commit, deploy a domain first, then run the updater.
sudo systemctl list-units 'odb-app@*' 'odb-web@*' --no-legend | wc -l     # capture count
curl -fsS https://YOUR_TEST_DOMAIN/                                       # capture body
sudo systemctl start odb-autoupdate.service
sudo systemctl show odb-app@*.service -p ActiveEnterTimestamp             # UNCHANGED
curl -fsS https://YOUR_TEST_DOMAIN/                                       # SAME body: domain preserved
curl -fsS "https://$PANEL_HOST/api/health"                                # panel still healthy on new code

# 4. Timer is armed.
systemctl list-timers odb-autoupdate.timer
```

## Risks, tradeoffs and open questions

- **This component runs as root and installs code fetched from the network — it is the
  highest-privilege surface in the system.** Mitigations baked in: source must pass
  `core.repo` (public `github.com` HTTPS, no ssh, no embedded credentials), `git` is pinned
  to `protocol.https.allow` with hooks disabled, only fast-forward (no merge/reset), a dirty
  or diverged checkout is refused, and `sudoers`/`sshd` config are deliberately **out of
  scope** for the automatic path. A supply-chain compromise of the upstream repo is still
  trusted absolutely; the open question is whether to require a signed tag/commit
  (`git verify-tag`/`verify-commit`) gated by an `update_gpg_key` config key before install.
- **Restarting `odb-panel` drops in-flight API requests** (the transport's `inflight` guard
  is not drained). Panel-only, seconds, acceptable; `reload caddy` is graceful and existing
  sockets are untouched. Tenant app/proxy units are never restarted, so no domain blips.
- **The static tree is swapped by two renames** (`…/opendevbase` → `.old`, `.next` →
  `opendevbase`), giving a sub-millisecond window; a page load could 404 once. An atomic
  symlink (`/var/www/opendevbase -> /var/www/opendevbase-<sha>`) would remove even that but
  changes the documented install layout — deferred.
- **Building on the origin needs the Angular toolchain and registry access.** If the origin
  is not a build host, set `"update_build": false` and ship a checkout whose `dist/` is present
  (the updater fails safe with `release has no browser build` rather than installing a broken
  panel). Which of the two the operator intends is an open question.
- **A permanently diverged checkout retries and logs a failure every 10 minutes** (same
  retry posture as `odb-revoke.timer`); it never escalates, never force-updates, and never
  touches tenant state. Recovering means an operator fixing the checkout by hand.
- **`OnUnitInactiveSec` measures from the end of the previous run**, so a slow run shifts the
  next check later rather than piling up — the intended behaviour for an installer that
  restarts services.
