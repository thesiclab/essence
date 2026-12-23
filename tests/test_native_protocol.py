"""Exercise the installed-style isolated subprocess against disposable stores."""
import errno
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
WIRE = json.loads((REPO / 'contracts/v1/onboarding.json').read_text())
META = '.essence-store.json'


class NativeStore(unittest.TestCase):
    def setUp(self):
        # Fixtures are built owner-only, like a real store, so a host umask of 0002 (Ubuntu's default) does not turn
        # them into stores the companion repairs.
        self.addCleanup(os.umask, os.umask(0o077))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.root = self.home / 'store'
        self.entry = REPO / WIRE['entry']

    def raw(self, data, *, umask=0o022, foreign_owner=None):
        cmd = [sys.executable, '-I', '-S', str(self.entry)]
        if foreign_owner is not None:
            program = '''
import os, runpy, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
import essence_store as store
check = store.check_entry
def different_owner(st, path, *args, **kw):
    if path == sys.argv[2]:
        from unittest.mock import patch
        with patch.object(os, 'getuid', return_value=os.getuid() + 1):
            return check(st, path, *args, **kw)
    return check(st, path, *args, **kw)
store.check_entry = different_owner
runpy.run_path(sys.argv[1], run_name='__main__')
'''
            cmd = [sys.executable, '-IBS', '-c', program, str(self.entry), foreign_owner]
        p = subprocess.run(cmd, input=data, umask=umask, cwd=self.home,
                           env={'HOME': str(self.home), 'PYTHONPATH': str(self.home)},
                           capture_output=True, timeout=5)
        self.assertEqual((0, b''), (p.returncode, p.stderr))
        self.assertLessEqual(len(p.stdout), 1024 * 1024)
        return json.loads(p.stdout)

    def call(self, op, **args):
        args.setdefault('path', str(self.root))
        return self.raw(json.dumps(dict(v=1, id='test', op=op, args=args)).encode())

    def migrate(self):
        return self.call('store.migrate', fromFormat=0)['result']['migrationId']

    def legacy(self):
        self.root.mkdir()
        (self.root / 'portrait.md').write_text('### 1. IDENTITY\n\nAn edited portrait.\n')
        (self.root / 'landscapes').mkdir()
        for name in ('first.md', 'second.md'):
            (self.root / 'landscapes' / name).write_text('An edited landscape.\n')
        book = self.root / 'sketchbook'
        book.mkdir()
        (book / '2026-01.md').write_text('A sketch.\n')
        (book / 'current.md').symlink_to('2026-01.md')

    def test_conformance(self):
        # Install the entry next to a real package manifest, not a test-only
        # version override. The public example's 3.8.0 is not the legacy pin.
        pkg = self.home / 'package'
        self.entry = pkg / WIRE['entry']
        self.entry.parent.mkdir(parents=True)
        for src in (REPO / 'scripts').glob('*.py'):
            shutil.copy(src, self.entry.parent)
        shutil.copytree(REPO / 'templates', pkg / 'templates')
        (pkg / 'hooks').mkdir()
        shutil.copy(REPO / 'hooks/essence-scan.py', pkg / 'hooks')
        shutil.copy(REPO / 'hooks/essence-brush-rules.py', pkg / 'hooks')
        (pkg / 'package.json').write_text('{"version":"3.8.0"}')
        self.legacy()
        fresh = self.home / 'fresh'
        future = self.home / 'future'
        future.mkdir()
        (future / META).write_text('{"format":20}')
        migration = None
        for example in WIRE['fixtures']:
            request = json.loads(json.dumps(example['request']))
            expected = json.loads(json.dumps(example['response']))
            with self.subTest(request=request['id']):
                if 'path' in request['args']:
                    path = fresh if request['op'] == 'store.create' else self.root
                    if request['args']['path'] == '/selected/future-store':
                        path = future
                    request['args']['path'] = str(path)
                if request['op'] == 'store.undoMigration':
                    request['args']['migrationId'] = migration
                    (self.root / 'portrait.md').write_text('A later edit.\n')
                actual = self.raw(json.dumps(request).encode())
                if request['op'] == 'describe' and expected['ok']:
                    # The onboarding example specifies required capabilities, not an exhaustive list.
                    advertised = actual['result'].pop('capabilities')
                    for key, major in expected['result'].pop('capabilities').items():
                        self.assertEqual(advertised.get(key), major)
                if request['op'] == 'store.migrate':
                    migration = actual['result']['migrationId']
                    self.assertTrue(migration)
                    self.assertIsInstance(migration, str)
                    expected['result']['migrationId'] = migration
                self.assertEqual(actual, expected)

    def test_sketch_and_check_over_isolated_wire(self):
        self.call('store.create', scope='work')
        month = self.call('sketch.append', text='Plant peas.')['result']['id']
        self.assertRegex(month, r'^month:[0-9]{4}-[0-9]{2}$')
        self.assertIn(' Plant peas.\n', (self.root / 'sketchbook' / (month[6:] + '.md')).read_text())
        listed = self.call('check.list')['result']
        example = next(r for r in listed['rules'] if r['id'] == 'sign-off')['examples'][0]
        self.call('check.set', id='sign-off', enabled=True, baseHash=listed['baseHash'])
        args = {'reply': example, 'userText': 'Thanks.'}
        fired = self.call('check.evaluate', enabledIds=['sign-off'], **args)['result']['fired']
        self.assertEqual(fired['id'], 'sign-off')
        self.assertIn('Good night', fired['reason'])
        self.assertEqual({'fired': None}, self.call('check.evaluate', enabledIds=[], **args)['result'])
        claim = dict(reply="I'm back.", userText='Thanks.', facts={'restarted': False})
        fired = self.call('check.evaluate', enabledIds=['restart-claim'], **claim)['result']['fired']
        self.assertEqual('restart-claim', fired['id'])
        held = {'held': [{'key': 'brief.md', 'agent': 'Builder'}]}
        fired = self.call('hook.evaluate', id='spawn-guard', facts=held)['result']['fired']
        self.assertEqual('spawn-guard', fired['id'])
        self.assertEqual('invalid_request', self.call('hook.evaluate', id='spawn-guard')['error']['code'])
        ended = dict(reply='Next step.', userText='Go.', facts={'ended': [{'id': 'Builder', 'status': 'failed'}]})
        self.assertEqual('unfinished-work',
                         self.call('check.evaluate', enabledIds=['unfinished-work'], **ended)['result']['fired']['id'])
        fired = self.call('hook.evaluate', id='repo-delete', facts={'command': 'gh repo delete a/b'})['result']['fired']
        self.assertEqual('repo-delete', fired['id'])
        fired = self.call('hook.evaluate', id='brush-rules', facts={'document': 'landscape:none'})['result']['fired']
        self.assertIsNone(fired)

    def test_release_check_accepts_current_engine(self):
        # The npm publish run gates on this script; it must keep up with capability bumps.
        version = json.loads((REPO / 'package.json').read_text())['version']
        p = subprocess.run([sys.executable, '-I', '-S', str(REPO / 'scripts/check-native-release.py'), str(REPO), version],
                           cwd=self.home, env={'HOME': str(self.home), 'PATH': os.defpath},
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((0, ''), (p.returncode, p.stderr))

    def test_handshake_never_discovers_store_or_cwd_module(self):
        poison = self.home / 'essence_store.py'
        poison.write_text('raise RuntimeError("workspace was imported")')
        response = self.raw(b'{"v":1,"id":"hello","op":"describe","args":{},"optional":true}')
        self.assertTrue(response['result']['packageVersion'])
        self.assertEqual(set(self.home.iterdir()), {poison})

    def test_bounded_wire_rejects_malformed_requests(self):
        for raw in (b'', b'{} {}', b'\xff', b'[' * 1300 + b']' * 1300,
                    b'{"id":"x","v":true,"op":"describe","args":{}}',
                    b'{"id":"x","v":1,"op":"describe","op":"other","args":{}}',
                    b' ' * (1024 * 1024 + 1)):
            with self.subTest(length=len(raw)):
                self.assertEqual(self.raw(raw)['error']['code'], 'invalid_request')
        self.assertEqual(self.call('unrecognized')['error']['code'], 'unknown_operation')

    def test_empty_missing_and_existing_destination(self):
        self.assertEqual(self.call('store.inspect')['result']['kind'], 'missing')
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        self.assertEqual(self.call('store.inspect')['result']['kind'], 'empty')
        self.assertEqual(self.call('store.create', scope='work')['error']['code'], 'conflict')
        self.assertEqual(list(self.root.iterdir()), [])
        (self.root / 'other.txt').touch()
        self.assertEqual(self.call('store.inspect')['error']['code'], 'not_store')

    def test_private_neutral_create_and_no_overwrite(self):
        q = json.dumps(dict(v=1, id='test', op='store.create', args=dict(path=str(self.root), scope='personal')))
        self.assertEqual(self.raw(q.encode(), umask=0o777)['result']['kind'], 'native')
        seed = (self.root / 'portrait.md').read_text()
        headings = [line for line in seed.splitlines() if line.startswith('### ')]
        self.assertEqual(len(headings), 11)
        self.assertEqual(headings[0], '### 1. IDENTITY')
        self.assertNotIn('~/.claude', seed)
        self.assertEqual(json.loads((self.root / META).read_text())['scope'], 'personal')
        for p in (self.root, *self.root.rglob('*')):
            self.assertFalse(p.is_symlink())
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o700 if p.is_dir() else 0o600)
        (self.root / 'portrait.md').write_text('Keep this portrait.')
        self.assertEqual(self.call('store.create', scope='work')['error']['code'], 'conflict')
        self.assertEqual((self.root / 'portrait.md').read_text(), 'Keep this portrait.')

    def test_future_format_never_mutates(self):
        self.root.mkdir()
        marker = self.root / META
        data = b'{"format":99,"future":"keep"}'
        marker.write_bytes(data)
        for op, args in [('store.inspect', {}), ('store.migrate', {'fromFormat': 0}),
                         ('store.undoMigration', {'migrationId': 'x'})]:
            self.assertEqual(self.call(op, **args)['error']['code'], 'unsupported_format')
            self.assertEqual(list(self.root.iterdir()), [marker])
            self.assertEqual(marker.read_bytes(), data)

    def test_repairs_and_reports_each_loose_mode_once(self):
        self.call('store.create', scope='work')
        fixtures = {
            'strokes/undo-log.md': (0o664, 0o644, 'group-writable'),
            'strokes/shared.md': (0o666, 0o644, 'group-writable and other-writable'),
            'sketchbook/2026-01.md': (0o640, 0o600, 'group-readable'),
        }
        for rel, (mode, _, _) in fixtures.items():
            p = self.root / rel
            p.write_text(rel)
            p.chmod(mode)
        (self.root / 'sketchbook/current.md').symlink_to('2026-01.md')
        (self.root / 'strokes').chmod(0o770)
        reply = self.call('store.inspect')
        self.assertEqual(reply['result']['kind'], 'native')
        self.assertCountEqual(reply['warnings'], ['fixed: strokes was group-writable'] + [
            f'fixed: {rel} was {reason}' for rel, (_, _, reason) in fixtures.items()])
        self.assertEqual(stat.S_IMODE((self.root / 'strokes').stat().st_mode), 0o750)
        for rel, (_, mode, _) in fixtures.items():
            p = self.root / rel
            self.assertEqual(p.read_text(), rel)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), mode)
        self.assertNotIn('warnings', self.call('store.inspect'))

    def test_refuses_foreign_owned_file_without_repairing_it(self):
        self.call('store.create', scope='work')
        rel = 'strokes/foreign.md'
        path = self.root / rel
        path.touch(mode=0o600)
        path.chmod(0o666)
        q = dict(v=1, id='test', op='store.inspect', args=dict(path=str(self.root)))
        reply = self.raw(json.dumps(q).encode(), foreign_owner=rel)
        self.assertEqual(reply['error']['code'], 'unsafe_store')
        self.assertIn(rel, reply['error']['message'])
        self.assertIn('owned by another user', reply['error']['message'])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o666)

    @unittest.skipUnless(sys.platform == 'linux', 'Linux POSIX ACLs')
    def test_refuses_access_and_default_acl_write_grants(self):
        self.call('store.create', scope='work')
        acl = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *entry) for entry in (
            (1, 7, 0xffffffff), (2, 6, os.getuid() + 1), (4, 0, 0xffffffff),
            (16, 6, 0xffffffff), (32, 0, 0xffffffff)))
        path = self.root / 'strokes/acl.md'
        path.touch(mode=0o600)
        for path, kind in ((path, 'access'), (self.root / 'strokes', 'default'), (self.root, 'default')):
            with self.subTest(kind=kind, path=path.name):
                key = 'system.posix_acl_' + kind
                try:
                    os.setxattr(path, key, acl)
                except OSError as exc:
                    if exc.errno == errno.ENOTSUP:
                        self.skipTest('temporary filesystem does not support POSIX ACLs')
                    raise
                try:
                    before = os.getxattr(path, key), path.stat().st_mode
                    reply = self.call('store.inspect')
                    self.assertEqual(reply['error']['code'], 'unsafe_store')
                    shown = path.relative_to(self.root) if path.is_relative_to(self.root) else path
                    self.assertIn(str(shown), reply['error']['message'])
                    self.assertIn('ACL', reply['error']['message'])
                    self.assertEqual((os.getxattr(path, key), path.stat().st_mode), before)
                finally:
                    os.removexattr(path, key)

    @unittest.skipUnless(sys.platform == 'linux', 'Linux POSIX ACLs')
    def test_default_acl_on_a_parent_folder_keeps_the_store_open(self):
        # A default ACL only shapes entries created later; it cannot redirect the path to this store.
        self.call('store.create', scope='work')
        acl = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *entry) for entry in (
            (1, 7, 0xffffffff), (2, 7, os.getuid() + 1), (4, 5, 0xffffffff),
            (16, 7, 0xffffffff), (32, 5, 0xffffffff)))
        try:
            os.setxattr(self.home, 'system.posix_acl_default', acl)
        except OSError as exc:
            if exc.errno == errno.ENOTSUP:
                self.skipTest('temporary filesystem does not support POSIX ACLs')
            raise
        self.addCleanup(os.removexattr, self.home, 'system.posix_acl_default')
        self.assertEqual(self.call('store.inspect')['result']['kind'], 'native')
        self.assertIn('text', self.call('browse.read', id='portrait')['result'])

    def test_legacy_round_trip_preserves_custom_content_and_local_pointer(self):
        self.legacy()
        cur = self.root / 'sketchbook/current.md'
        cur.unlink()
        cur.symlink_to(cur.parent / '2026-01.md')
        custom = self.root / 'extra.sh'
        custom.write_text('#!/bin/sh\ntouch should-not-exist\n')
        custom.chmod(0o700)
        def snapshot():
            return {p.relative_to(self.root): os.readlink(p) if p.is_symlink() else p.read_bytes()
                    for p in self.root.rglob('*') if p.is_file()}
        before = snapshot()
        self.assertEqual(self.call('store.inspect')['result']['kind'], 'legacy')
        token = self.migrate()
        self.assertEqual(self.call('store.inspect')['result']['migrationId'], token)
        self.assertEqual(self.call('store.undoMigration', migrationId=token)['result']['kind'], 'legacy')
        self.assertEqual(snapshot(), before)
        self.assertFalse((self.home / 'should-not-exist').exists())

    def test_undo_preserves_new_pending_state(self):
        self.legacy()
        token = self.migrate()
        state = self.root / '.essence-state'
        state.mkdir(mode=0o700)
        (state / 'pending').write_bytes(b'pending proposal')
        self.assertEqual(self.call('store.undoMigration', migrationId=token)['error']['code'], 'conflict')
        self.assertTrue((self.root / META).exists())
        self.assertEqual((state / 'pending').read_bytes(), b'pending proposal')

    def interrupted(self, prefix):
        token = self.migrate()
        marker = self.root / META
        record = marker.read_bytes()
        digest = json.loads(record)['migration']['documentsHash']
        stage = self.root / '.essence-migration' / f'apply-{token}-{digest}'
        marker.rename(stage)
        stage.write_bytes(record[:prefix])
        return stage, token

    def test_explicit_recovery_before_and_after_complete_staging(self):
        self.legacy()
        for cut in (0, 17, None):
            with self.subTest(cut=cut):
                stage, token = self.interrupted(cut)
                before = stage.read_bytes()
                self.assertEqual(self.call('store.inspect')['error']['code'], 'conflict')
                self.assertEqual(stage.read_bytes(), before)
                self.assertEqual(self.migrate(), token)
                self.assertFalse(stage.exists())
                self.assertEqual(self.call('store.undoMigration', migrationId=token)['result']['kind'], 'legacy')

    def test_changed_tree_during_interruption_is_not_overwritten(self):
        self.legacy()
        stage, _ = self.interrupted(4)
        (self.root / 'portrait.md').write_text('Edit after interruption.')
        self.assertEqual(self.call('store.migrate', fromFormat=0)['error']['code'], 'conflict')
        self.assertTrue(stage.exists())
        self.assertFalse((self.root / META).exists())

    def test_bad_journal_is_not_replaced_or_echoed(self):
        self.legacy()
        stage, _ = self.interrupted(0)
        stage.write_text('unknown private contents')
        reply = self.call('store.migrate', fromFormat=0)
        self.assertEqual(reply['error']['code'], 'unsafe_store')
        self.assertNotIn('unknown private', str(reply))
        self.assertEqual(stage.read_text(), 'unknown private contents')

    def test_refuses_links_special_files_and_unsafe_roots(self):
        self.legacy()
        outside = self.home / 'private'
        outside.write_text('private')
        link = self.root / 'bad'
        for make, reason in ((lambda: link.symlink_to(outside), 'symbolic link'),
                             (lambda: os.link(outside, link), 'hardlinked file'),
                             (lambda: os.mkfifo(link), 'special file')):
            make()
            for op, args in [('store.inspect', {}), ('store.migrate', {'fromFormat': 0})]:
                error = self.call(op, **args)['error']
                self.assertEqual(error['code'], 'unsafe_store')
                self.assertIn(f'bad: {reason}', error['message'])
            link.unlink()
        book = self.root / 'sketchbook/current.md'
        book.unlink()
        book.symlink_to(outside)
        self.assertEqual(self.call('store.inspect')['error']['code'], 'unsafe_store')
        redirected = self.home / 'another'
        redirected.symlink_to(self.root)
        self.assertEqual(self.call('store.create', path=str(redirected / 'child'), scope='work')['error']['code'], 'unsafe_store')
        self.assertFalse((self.root / 'child').exists())

    def test_mode_change_blocks_undo(self):
        self.legacy()
        token = self.migrate()
        p = self.root / 'portrait.md'
        p.chmod(p.stat().st_mode ^ 0o100)
        self.assertEqual(self.call('store.undoMigration', migrationId=token)['error']['code'], 'conflict')
        self.assertTrue((self.root / META).is_file())

    def test_interrupted_undo_only_consumes_its_own_marker(self):
        self.legacy()
        token = self.migrate()
        marker = self.root / META
        original = marker.read_bytes()
        digest = json.loads(original)['migration']['documentsHash']
        stage = self.root / '.essence-migration' / f'undo-{token}-{digest}'
        marker.rename(stage)
        self.assertEqual(self.call('store.inspect')['error']['code'], 'conflict')
        marker.write_bytes(b'{"format":22}')
        self.assertEqual(self.call('store.undoMigration', migrationId=token)['error']['code'], 'unsupported_format')
        self.assertEqual(stage.read_bytes(), original)
        self.assertEqual(marker.read_bytes(), b'{"format":22}')
        marker.unlink()
        self.assertEqual(self.call('store.undoMigration', migrationId=token)['result']['kind'], 'legacy')

    def test_refuses_malformed_format_one_without_rewriting(self):
        self.legacy()
        m = self.root / META
        data = json.dumps({'format': 1, 'storeId': 'a' * 32, 'migration': None})
        m.write_text(data)
        self.assertEqual(self.call('store.inspect')['error']['code'], 'unsafe_store')
        self.assertEqual(self.call('store.migrate', fromFormat=0)['error']['code'], 'unsafe_store')
        self.assertEqual(m.read_text(), data)

    def test_rejects_redirectable_ancestor(self):
        self.legacy()
        self.home.chmod(0o777)
        try:
            error = self.call('store.inspect')['error']
            self.assertEqual(error['code'], 'unsafe_store')
            self.assertIn(f'{self.home}: ancestor is writable', error['message'])
            self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o777)
        finally:
            self.home.chmod(0o700)

    @unittest.skipUnless(sys.platform == 'darwin', 'Darwin extended ACLs')
    def test_refuses_extended_access_grant_before_create(self):
        parent = self.home / 'profile'
        parent.mkdir(mode=0o700)
        rule = 'group:everyone allow list,add_file,directory_inherit,file_inherit'
        subprocess.run(['/bin/chmod', '+a', rule, str(parent)], check=True)
        try:
            self.assertEqual(self.call('store.create', path=str(parent / 'new'), scope='work')['error']['code'],
                             'unsafe_store')
            self.assertFalse((parent / 'new').exists())
        finally:
            subprocess.run(['/bin/chmod', '-N', str(parent)], check=True)

    def test_shared_lock_excludes_migration_without_sidecars(self):
        self.legacy()
        before = set(self.root.iterdir())
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH)
            self.assertEqual(self.call('store.inspect')['result']['kind'], 'legacy')
            self.assertEqual(self.call('store.migrate', fromFormat=0)['error']['code'], 'conflict')
        finally:
            os.close(fd)
        self.assertEqual(set(self.root.iterdir()), before)
