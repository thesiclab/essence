"""Journal, review and range behavior across independent native invocations."""
import concurrent.futures
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_native_proposals as protocol

# Makes the current code write what Essence 4.0.0 and earlier wrote: the identity of the checksum file is bound
# in the snapshot ID, and the file is a second entry in every record that changes the portrait.
OLD_FORMAT = '''import essence_proposal as p
base, commit = p.base, j.commit
def old_base(fd, *args):
    snapshot = base(fd, *args)
    snapshot.identities['digest'] = p.image(fd, p.DIGEST, 256)[1]
    return snapshot
def old_commit(root, db, identity, names, event, files, expected=None):
    if 'portrait' in files:
        stamp, seen = p.image(root, p.DIGEST, 256)
        line = j.digest(files['portrait'][1]) + '  portrait.md\\n'
        files, expected = dict(files, digest=(stamp, line.encode())), dict(expected, digest=seen)
    commit(root, db, identity, names, event, files, expected)
p.base, j.commit = old_base, old_commit
'''


class Changes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'store'
        self.portrait = self.root / 'portrait.md'
        self.stamp = self.root / 'portrait.md.sha256'
        self.ok('store.create', scope='personal')
        self.doc = protocol.orchard(self.root)
        self.original = self.doc.read_bytes()
        self.key = dict(profileId='demo', sessionId='one', branchId='main')

    def call(self, op, **args):
        return protocol.call(op, dict(path=str(self.root), **args))

    def ok(self, op, **args):
        reply = self.call(op, **args)
        self.assertTrue(reply['ok'], reply)
        return reply['result']

    def stage_args(self, start, end=None, profile='demo', empty=False):
        end = start if end is None else end
        source = dict(self.key, profileId=profile, start=start, end=end, firstId=f'm{start}', lastId=f'm{end}')
        model = dict(provider='fixture', id='example')
        base = dict(source=source, model=model, schemaVersion=2, targets=[dict(documentId='landscape:orchard')])
        prepared = self.ok('proposal.prepare', **base,
                           messages=[dict(role='user', text='Short notes please.')])
        prompt = json.loads(prepared['prompt'])
        edit = dict(protocol.WIRE['modelOutput']['edits'][0], baseHash=prompt['targets'][0]['baseHash'])
        return dict(base, snapshotId=prepared['snapshotId'],
                    output=json.dumps({'schemaVersion': 2, 'requestHash': prompt['requestHash'],
                                       'edits': [] if empty else [edit]}))

    def record(self, **args):
        return self.ok('proposal.record', **args)['proposalId']

    def history(self):
        return self.ok('history.list', profileId='demo')['items']

    def test_review_approve_history_audited_undo(self):
        self.doc.chmod(0o640)
        args = self.stage_args(4)
        pid = self.record(**args)
        self.assertEqual(self.original, self.doc.read_bytes())
        self.assertEqual(self.record(**args), pid)
        self.assertEqual(self.ok('proposal.list', profileId='demo')['items'][0]['status'], 'pending')
        change, = self.ok('proposal.review', proposalId=pid)['changes']
        self.assertEqual(change, protocol.WIRE['reviewDeltaExample'])
        self.ok('proposal.approve', proposalId=pid)
        data = self.doc.read_bytes()
        self.assertFalse(self.stamp.exists())
        self.assertEqual(data, self.original + change['after'].encode() + b'\n')
        self.assertEqual(self.record(**args), pid)
        self.ok('proposal.approve', proposalId=pid)
        tx, = self.history()
        self.assertEqual(tx['kind'], 'approve')
        tid = tx['transactionId']
        self.assertEqual(self.ok('history.previewUndo', transactionId=tid)['changes'][0]['before'], change['after'])
        undone = self.ok('history.undo', transactionId=tid)
        self.assertNotEqual(undone['transactionId'], tid)
        self.assertEqual([t['kind'] for t in self.history()], ['undo', 'approve'])
        self.assertEqual(self.original, self.doc.read_bytes())
        self.assertEqual(self.doc.stat().st_mode & 0o777, 0o640)
        self.assertFalse(self.stamp.exists())
        self.assertEqual(self.ok('proposal.cursors', **self.key)['accepted'], [args['source']])
        self.assertEqual(self.call('history.undo', transactionId=tid)['error']['code'], 'conflict')
        state = self.root/'.essence-state'
        self.assertEqual(state.stat().st_mode & 0o077, 0)
        for path in state.iterdir():
            if not path.name.startswith('held-'):  # Displaced originals retain their original policy.
                self.assertEqual(path.stat().st_mode & 0o077, 0)

    def hooked(self, hook, op, **args):
        program = ('import sys, os, runpy\nsys.path.insert(0, sys.argv[1]); import essence_journal as j\n'
                   + hook + '\nrunpy.run_path(sys.argv[2],run_name="__main__")')
        proc = subprocess.run([sys.executable, '-IBS', '-c', program, str(protocol.ENTRY.parent), str(protocol.ENTRY)],
                              input=json.dumps(dict(v=1, id='race', op=op, args=dict(args, path=str(self.root)))),
                              capture_output=True, text=True, timeout=5, check=True)
        return json.loads(proc.stdout)

    def hooked_approve(self, pid, hook):
        return self.hooked(hook, 'proposal.approve', proposalId=pid)

    def old_stamp(self, data):
        self.stamp.write_text(hashlib.sha256(data).hexdigest() + '  portrait.md\n')
        self.stamp.chmod(0o600)

    def old_record(self, start):
        with mock.patch.object(self, 'call', lambda op, **args: self.hooked(OLD_FORMAT, op, **args)):
            args = self.stage_args(start)
            return args, self.record(**args)

    def test_landscape_proposal_waiting_since_an_old_version_can_be_approved(self):
        self.old_stamp(self.original)
        args, pid = self.old_record(1)
        self.assertNotEqual(args['snapshotId'], self.stage_args(1)['snapshotId'])
        self.ok('proposal.approve', proposalId=pid)
        self.assertNotEqual(self.doc.read_bytes(), self.original)

    def test_facts_run_prepared_by_an_old_version_can_be_recorded_and_approved(self):
        messages = [dict(role='user', text='The pears ship on Friday.')]
        base = dict(source=dict(self.key, start=1, end=1, firstId='m1', lastId='m1'), schemaVersion=2, facts=True,
                    model=dict(provider='fixture', id='example'), targets=[dict(documentId='landscape:orchard')])
        prepared = self.hooked(OLD_FORMAT, 'proposal.prepare', messages=messages, **base)['result']
        prompt = json.loads(prepared['prompt'])
        edit = dict(documentId='landscape:orchard', baseHash=prompt['targets'][0]['baseHash'], reason='A new fact.',
                    append='- The pears ship on Friday.')
        output = dict(schemaVersion=2, requestHash=prompt['requestHash'], edits=[edit], suggestions=[])
        pid = self.record(snapshotId=prepared['snapshotId'], output=json.dumps(output), messages=messages, **base)
        self.ok('proposal.approve', proposalId=pid)
        self.assertIn('- The pears ship on Friday.\n', self.doc.read_text())

    def test_interrupted_old_portrait_change_is_restored(self):
        portrait = self.portrait.read_bytes()
        self.old_stamp(portrait)
        stamp = self.stamp.read_bytes()
        page = self.ok('browse.read', id='portrait')
        edit = dict(id='portrait', baseHash=page['baseHash'], text=page['text'] + 'More.\n')
        for swaps in (1, 2):
            with self.subTest(swaps=swaps):
                self.crash('browse.edit', edit, 'after', OLD_FORMAT, swaps)
                self.assertNotEqual(self.portrait.read_bytes(), portrait)
                self.assertEqual(self.stamp.read_bytes() == stamp, swaps == 1)
                self.assertTrue(self.ok('proposal.recover')['recovered'])
                self.assertEqual((self.portrait.read_bytes(), self.stamp.read_bytes()), (portrait, stamp))

    def test_leftover_checksum_file_never_blocks_or_changes(self):
        portrait = self.portrait.read_bytes()
        self.old_stamp(b'an older portrait')
        self.stamp.chmod(0o400)
        stale = self.stamp.read_bytes()
        named = self.ok('portrait.setName', name='Alex')
        self.assertNotEqual(self.portrait.read_bytes(), portrait)
        self.ok('history.undo', transactionId=named['transactionId'])
        self.assertEqual((self.portrait.read_bytes(), self.stamp.read_bytes()), (portrait, stale))

    def test_record_preserves_unrelated_private_scratch_file(self):
        state = self.root/'.essence-state'
        state.mkdir(mode=0o700)
        owner_file = state/'write.part'
        owner_file.write_bytes(b'Owner recovery copy.')
        self.record(**self.stage_args(1))
        self.assertEqual(owner_file.read_bytes(), b'Owner recovery copy.')

    def test_restored_pending_intent_cannot_reverse_a_committed_approval(self):
        args = self.stage_args(1)
        self.ok('proposal.approve', proposalId=self.record(**args))
        state = self.root/'.essence-state'
        pending = state/'pending.json'
        with pending.open('xb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(max(state.glob('event-*.json')).read_bytes())
        applied = self.doc.read_bytes()
        self.assertTrue(self.ok('proposal.recover')['recovered'])
        self.assertEqual(self.doc.read_bytes(), applied)
        self.assertEqual(self.ok('proposal.cursors', **self.key)['accepted'], [args['source']])
        self.assertEqual([x['kind'] for x in self.history()], ['approve'])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux POSIX access ACL')
    def test_same_mode_acl_change_invalidates_staged_proposal(self):
        absent_id = 0xffffffff
        # An extra named entry with no permissions: no access is granted by this test.
        entries = [(1,6,absent_id), (2,0,os.getuid()+1), (4,4,absent_id), (16,4,absent_id), (32,0,absent_id)]
        acl = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *e) for e in entries)
        os.setxattr(self.doc, 'system.posix_acl_access', acl)
        mode = self.doc.stat().st_mode
        pid = self.record(**self.stage_args(1))
        os.removexattr(self.doc, 'system.posix_acl_access')
        self.assertEqual(self.doc.stat().st_mode, mode)
        self.assertEqual(self.call('proposal.approve', proposalId=pid)['error']['code'], 'conflict')
        self.assertEqual(self.doc.read_bytes(), self.original)

    def test_policy_change_during_a_save_is_refused_and_kept(self):
        # The same mode with the ACL removed: once after staging, once right before the exchange.
        hooks = {'staged': '''original = j.publish
def change(db, name, raw):
    original(db, name, raw)
    if name == j.JOURNAL:
        drop('../landscapes/orchard.md', db)
j.publish = change''', 'exchange': '''original = j.exchange
def change(src_fd, src, dst_fd, dst):
    j.exchange = original
    drop(src, src_fd)
    original(src_fd, src, dst_fd, dst)
j.exchange = change'''}
        drop = '''def drop(name, folder):
    fd = os.open(name, os.O_RDONLY, dir_fd=folder)
    os.removexattr(fd, 'system.posix_acl_access')
    os.close(fd)
'''
        for i, (point, hook) in enumerate(hooks.items(), 1):
            with self.subTest(point=point):
                protocol.grant_read(self, self.doc)
                pid = self.record(**self.stage_args(i))
                error = self.hooked_approve(pid, drop + hook)['error']
                self.assertEqual(error['code'], 'conflict')
                self.assertIn('access permissions', error['message'])
                self.assertEqual(self.doc.read_bytes(), self.original)
                self.assertEqual(protocol.policy(self.doc)[0], 0o640)
                self.assertNotIn('system.posix_acl_access', protocol.policy(self.doc)[3])
                if point == 'staged':  # Nothing was exchanged, so no staged copy stays behind.
                    self.assertEqual(list((self.root/'.essence-state').glob('held-*')), [])

    def test_failed_journal_write_drops_staged_copies_unless_recovery_needs_them(self):
        pid = self.record(**self.stage_args(1))
        state = self.root/'.essence-state'
        for renamed in (False, True):
            with self.subTest(renamed=renamed):
                reply = self.hooked_approve(pid, f'''original = j.publish
def fail(db, name, raw):
    if name != j.JOURNAL or {renamed}:
        original(db, name, raw)
    if name == j.JOURNAL:
        raise OSError(28, 'synthetic full disk')
j.publish = fail''')
                self.assertEqual(reply['error']['code'], 'io_error')
                self.assertEqual((state/'pending.json').exists(), renamed)
                self.assertEqual(bool(list(state.glob('held-*'))), renamed)
        self.assertTrue(self.ok('proposal.recover')['recovered'])
        self.assertEqual(self.doc.read_bytes(), self.original)
        self.ok('proposal.approve', proposalId=pid)

    def test_change_caught_right_before_the_exchange_leaves_no_staged_copy(self):
        pid = self.record(**self.stage_args(1))
        reply = self.hooked_approve(pid, '''original = j.move
def change(root, db, event, rollback):
    if not rollback:
        with os.fdopen(os.open('landscapes/orchard.md', os.O_WRONLY|os.O_APPEND, dir_fd=root), 'ab') as f:
            f.write(b'Editor note.')
    original(root, db, event, rollback)
j.move = change''')
        self.assertEqual(reply['error']['code'], 'conflict')
        self.assertEqual(self.doc.read_bytes(), self.original+b'Editor note.')
        self.assertEqual(list((self.root/'.essence-state').glob('held-*')), [])

    def test_staged_copy_sits_in_an_owner_only_folder(self):
        # The staged copy carries the shared file's own policy. The folder keeps others out.
        protocol.grant_read(self, self.doc)
        pid = self.record(**self.stage_args(1))
        state = self.root/'.essence-state'
        key = 'system.posix_acl_access'
        absent_id = 0xffffffff

        def grant(perm):
            entries = [(1, 7, absent_id), (2, perm, os.getuid()+1), (4, 0, absent_id), (16, perm, absent_id),
                       (32, 0, absent_id)]
            os.setxattr(state, key, struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *e) for e in entries))

        for loosen in (lambda: state.chmod(0o755), lambda: grant(5)):
            loosen()
            self.crash('proposal.approve', {'proposalId': pid}, 'before')
            self.assertEqual(state.stat().st_mode & 0o777, 0o700)  # The group bits are the ACL mask.
            self.assertTrue(list(state.glob('held-*-landscape:orchard')))
            self.ok('proposal.recover')
        staged = set(state.glob('held-*'))
        grant(7)
        self.assertEqual(self.call('proposal.approve', proposalId=pid)['error']['code'], 'unsafe_store')
        self.assertEqual(set(state.glob('held-*')), staged)
        self.assertEqual(self.doc.read_bytes(), self.original)

    def test_displaced_descriptor_save_is_restored_before_commit(self):
        args = self.stage_args(1)
        reply = self.hooked_approve(self.record(**args), '''original = j.move
def write_old(root, db, event, rollback):
    j.move = original
    with os.fdopen(os.open('landscapes/orchard.md', os.O_WRONLY|os.O_APPEND,dir_fd=root),'ab') as f:
        original(root, db, event, rollback)
        f.write(b'Late editor note.')
j.move = write_old''')
        self.assertEqual(reply['error']['code'], 'conflict')
        self.assertEqual(self.doc.read_bytes(), self.original+b'Late editor note.')
        self.assertEqual(self.ok('proposal.cursors', **self.key)['pending'], [args['source']])

    def test_displaced_descriptor_save_after_commit_reports_conflict_without_losing_either_version(self):
        with self.doc.open('ab') as f:
            self.ok('proposal.approve', proposalId=self.record(**self.stage_args(1)))
            applied = self.doc.read_bytes()
            f.write(b'Late editor note.')
        self.assertEqual(self.call('history.list', profileId='demo')['error']['code'], 'conflict')
        self.assertEqual(self.doc.read_bytes(), applied)
        held, = (self.root/'.essence-state').glob('held-*-landscape:orchard')
        self.assertEqual(held.read_bytes(), self.original+b'Late editor note.')

    def move_to_copy(self):
        """Continue on a copy of the store, as after a restore: new inodes and other modification times."""
        copy = self.root.with_name('copy')
        shutil.copytree(self.root, copy)
        for path in copy.rglob('*'):
            os.utime(path, (1_700_000_000, 1_700_000_000))
        self.root, self.doc = copy, copy/'landscapes/orchard.md'

    def test_copied_store_reads_history_learns_and_undoes_an_older_change(self):
        args = self.stage_args(1)
        self.ok('proposal.approve', proposalId=self.record(**args))
        tid = self.history()[0]['transactionId']
        applied = self.doc.read_bytes()
        self.move_to_copy()
        self.assertEqual(self.ok('proposal.status', source=args['source'])['status'], 'approved')
        self.assertEqual([i['status'] for i in self.ok('proposal.list', profileId='demo')['items']], ['approved'])
        self.assertEqual(self.ok('history.undo', transactionId=tid)['undoOf'], tid)
        self.assertEqual(self.doc.read_bytes(), self.original)
        self.ok('proposal.approve', proposalId=self.record(**self.stage_args(2)))
        self.assertEqual(self.doc.read_bytes(), applied)
        self.assertEqual([t['kind'] for t in self.history()], ['approve', 'undo', 'approve'])

    def test_copied_store_refuses_a_changed_or_missing_kept_file(self):
        args = self.stage_args(1)
        self.ok('proposal.approve', proposalId=self.record(**args))
        self.move_to_copy()
        held, = (self.root/'.essence-state').glob('held-*-landscape:orchard')
        held.write_bytes(self.original.swapcase())  # The same size, other content.
        self.assertEqual(self.call('proposal.status', source=args['source'])['error']['code'], 'conflict')
        held.write_bytes(self.original)
        self.ok('proposal.status', source=args['source'])
        held.unlink()
        self.assertEqual(self.call('proposal.status', source=args['source'])['error']['code'], 'conflict')

    def test_edit_during_an_undo_on_a_copied_store_is_kept(self):
        self.ok('proposal.approve', proposalId=self.record(**self.stage_args(1)))
        tid = self.history()[0]['transactionId']
        self.move_to_copy()
        applied = self.doc.read_bytes()
        reply = self.hooked('''original = j.commit
def edit(root, *args):
    with os.fdopen(os.open('landscapes/orchard.md', os.O_WRONLY|os.O_APPEND, dir_fd=root), 'ab') as f:
        f.write(b'Late editor note.')
    original(root, *args)
j.commit = edit''', 'history.undo', transactionId=tid)
        self.assertEqual(reply['error']['code'], 'conflict')
        self.assertEqual(self.doc.read_bytes(), applied+b'Late editor note.')
        self.assertEqual([t['kind'] for t in self.history()], ['approve'])

    def test_exchange_restores_an_external_save_between_compare_and_rename(self):
        args = self.stage_args(1)
        pid = self.record(**args)
        reply = self.hooked_approve(pid, '''original = j.exchange
def save(src_fd, src, dst_fd, dst):
    j.exchange = original
    j.new_file(src_fd, 'editor-save', b'Concurrent owner save.')
    os.replace('editor-save', src, src_dir_fd=src_fd, dst_dir_fd=src_fd)
    original(src_fd, src, dst_fd, dst)
j.exchange = save''')
        self.assertEqual(reply['error']['code'], 'conflict')
        self.assertEqual(self.doc.read_bytes(), b'Concurrent owner save.')
        self.assertEqual(self.ok('proposal.cursors', **self.key)['pending'], [args['source']])

    def test_failure_after_a_swap_rolls_back_before_reply(self):
        pid = self.record(**self.stage_args(1))
        original = self.doc.stat()
        reply = self.hooked_approve(pid, '''original = j.swap
def stop(*args):
    j.swap = original
    original(*args)
    raise OSError('synthetic publication failure')
j.swap = stop''')
        self.assertFalse(reply['ok'])
        self.assertEqual(self.doc.read_bytes(), self.original)
        self.assertEqual(self.doc.stat().st_ino, original.st_ino)
        self.assertFalse((self.root/'.essence-state/pending.json').exists())
        self.assertEqual(self.ok('proposal.review', proposalId=pid)['status'], 'pending')

    def test_same_bytes_at_a_new_inode_conflict_even_on_empty_approval(self):
        pid = self.record(**self.stage_args(1, empty=True))
        tmp = self.root/'new-portrait'
        tmp.write_bytes(self.doc.read_bytes())
        os.replace(tmp, self.doc)
        self.assertEqual(self.call('proposal.approve', proposalId=pid)['error']['code'], 'conflict')
        self.assertEqual(self.history(), [])

    def test_older_approval_cannot_undo_a_later_identical_after_image(self):
        self.ok('proposal.approve', proposalId=self.record(**self.stage_args(1)))
        first = self.history()[0]['transactionId']
        applied = self.doc.read_bytes()
        self.doc.write_bytes(self.original)
        self.ok('proposal.approve', proposalId=self.record(**self.stage_args(2)))
        self.assertEqual(self.doc.read_bytes(), applied)
        reply = self.call('history.undo', transactionId=first)
        self.assertEqual(reply['error']['code'], 'conflict')
        self.assertIn('later transaction', reply['error']['message'])
        self.assertEqual(self.doc.read_bytes(), applied)

    def test_replacement_preserves_mode_xattrs_owner_and_group(self):
        key = 'user.essence-test'
        if sys.platform == 'darwin':
            subprocess.run(['xattr', '-w', key, 'private-note', self.doc], check=True)
        else:
            os.setxattr(self.doc, key, b'private-note')
        self.doc.chmod(0o640)
        original = self.doc.stat()
        self.ok('proposal.approve', proposalId=self.record(**self.stage_args(1)))
        replaced = self.doc.stat()
        self.assertEqual((replaced.st_uid, replaced.st_gid, replaced.st_mode & 0o777),
                         (original.st_uid, original.st_gid, 0o640))
        note = (subprocess.check_output(['xattr', '-p', key, self.doc]).strip() if sys.platform == 'darwin'
                else os.getxattr(self.doc, key))
        self.assertEqual(note, b'private-note')

    def test_missing_terminal_event_does_not_reopen_a_rejected_range(self):
        args = self.stage_args(1)
        self.ok('proposal.reject', proposalId=self.record(**args))
        max((self.root/'.essence-state').glob('event-*.json')).unlink()
        self.assertEqual(self.call('proposal.status', source=args['source'])['error']['code'], 'unsafe_store')

    def test_range_replay_cannot_substitute_a_different_pending_submission(self):
        args = self.stage_args(1)
        pid = self.record(**args)
        empty = json.loads(args['output'])
        empty['edits'] = []
        for change in (dict(output=json.dumps(empty)), dict(model=dict(provider='fixture', id='other'))):
            reply = self.call('proposal.record', **dict(args, **change))
            self.assertEqual(reply['error']['code'], 'conflict')
        self.assertEqual(self.ok('proposal.review', proposalId=pid)['changes'], [protocol.WIRE['reviewDeltaExample']])

    def test_rejected_gaps_explicit_retry_and_approved_empty(self):
        first = self.stage_args(2, 4)
        pid = self.record(**first)
        self.ok('proposal.reject', proposalId=pid)
        self.assertEqual(self.ok('proposal.record', **first)['status'], 'rejected')
        overlap = self.stage_args(4, 6)
        self.assertEqual(self.ok('proposal.status', source=overlap['source'])['status'], 'overlap')
        self.assertEqual(self.call('proposal.record', **overlap)['error']['code'], 'conflict')
        moved = dict(first['source'], firstId='forged')
        self.assertEqual(self.ok('proposal.status', source=moved)['status'], 'overlap')
        shifted = dict(first['source'], start=30, end=32)
        self.assertEqual(self.ok('proposal.status', source=shifted)['status'], 'overlap')
        later = self.stage_args(10, 10, empty=True)
        self.ok('proposal.approve', proposalId=self.record(**later))
        self.assertEqual(self.ok('proposal.cursors', **self.key),
                         {'accepted':[later['source']], 'pending':[], 'rejected':[first['source']]})
        self.assertEqual(self.original, self.doc.read_bytes())
        retry = self.record(**first, retryRejected=True)
        self.assertNotEqual(pid, retry)
        self.assertEqual(self.ok('proposal.review', proposalId=pid)['status'], 'rejected')
        other = self.stage_args(2, 4, profile='other')
        self.record(**other)
        self.assertEqual(self.ok('proposal.cursors', **dict(self.key, profileId='other'))['pending'], [other['source']])

    def test_concurrent_writers_one_wins_undo_refuses_later_user_edit(self):
        args = [self.stage_args(i) for i in (1, 2)]
        ids = [self.record(**a) for a in args]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda pid: self.call('proposal.approve', proposalId=pid), ids))
        self.assertEqual(sum(r['ok'] for r in replies), 1, replies)
        self.assertEqual(next(r for r in replies if not r['ok'])['error']['code'], 'conflict')
        winner = next(i for i, r in enumerate(replies) if r['ok'])
        self.assertEqual(self.ok('proposal.cursors', **self.key)['accepted'], [args[winner]['source']])
        self.assertEqual(self.call('proposal.approve', proposalId=ids[1-winner])['error']['code'], 'conflict')
        self.doc.write_bytes(self.doc.read_bytes()+b'Manually edited.\n')
        tid = self.history()[0]['transactionId']
        self.assertEqual(self.call('history.undo', transactionId=tid)['error']['code'], 'conflict')
        self.assertTrue(self.doc.read_bytes().endswith(b'Manually edited.\n'))
        self.assertEqual(len(self.history()), 1)

    def crash(self, op, args, point, hook='', swaps=1):
        # Inject termination inside a separate process. No crash switch in shipped code.
        program = f'''import os,sys,json,runpy
sys.path.insert(0,sys.argv[1]); import essence_journal as journal
j = journal
{hook}
if sys.argv[2] == 'before':
    journal.move = lambda *a, **kw: os._exit(42)
else:
    swap, left = journal.swap, [{swaps}]
    def stop(*args):
        swap(*args); left[0] -= 1
        if not left[0]:
            os._exit(42)
    journal.swap = stop
runpy.run_path(sys.argv[3],run_name='__main__')'''
        request = {'v':1, 'id':'crash', 'op':op, 'args':dict(path=str(self.root), **args)}
        proc = subprocess.run([sys.executable, '-IBS', '-c', program, str(protocol.ENTRY.parent), point, str(protocol.ENTRY)],
                              input=json.dumps(request), capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, 42, proc.stderr)

    def test_interrupted_apply_restored_before_history_or_cursor_exposure(self):
        args = self.stage_args(1)
        pid = self.record(**args)
        for point in ('before','after'):
            self.crash('proposal.approve', {'proposalId':pid}, point)
            self.assertEqual(self.call('store.inspect')['error']['code'], 'conflict')
            self.assertEqual(self.ok('proposal.cursors', **self.key), {'accepted':[], 'pending':[args['source']], 'rejected':[]})
            self.assertEqual(self.original, self.doc.read_bytes())
            self.assertEqual(self.history(), [])
            self.assertFalse(self.ok('proposal.recover')['recovered'])
        self.ok('proposal.approve', proposalId=pid)
        applied = self.doc.read_bytes()
        tid = self.history()[0]['transactionId']
        self.crash('history.undo', {'transactionId':tid}, 'after')
        self.assertTrue(self.ok('proposal.recover')['recovered'])
        self.assertEqual(self.doc.read_bytes(), applied)
        self.assertEqual([t['kind'] for t in self.history()], ['approve'])

    def test_interrupted_apply_and_undo_keep_the_access_policy(self):
        protocol.grant_read(self, self.doc)
        before = protocol.policy(self.doc)
        pid = self.record(**self.stage_args(1))
        for point in ('before', 'after'):
            self.crash('proposal.approve', {'proposalId': pid}, point)
            self.assertEqual(protocol.policy(self.doc), before)
            self.assertTrue(self.ok('proposal.recover')['recovered'])
            self.assertEqual((self.doc.read_bytes(), protocol.policy(self.doc)), (self.original, before))
        self.ok('proposal.approve', proposalId=pid)
        applied = self.doc.read_bytes()
        tid = self.history()[0]['transactionId']
        for point in ('before', 'after'):
            self.crash('history.undo', {'transactionId': tid}, point)
            self.assertEqual(protocol.policy(self.doc), before)
            self.assertTrue(self.ok('proposal.recover')['recovered'])
            self.assertEqual((self.doc.read_bytes(), protocol.policy(self.doc)), (applied, before))
        self.ok('history.undo', transactionId=tid)
        self.assertEqual((self.doc.read_bytes(), protocol.policy(self.doc)), (self.original, before))

    def test_recovery_refuses_unknown_user_bytes(self):
        pid = self.record(**self.stage_args(1))
        self.crash('proposal.approve', {'proposalId':pid}, 'after')
        self.doc.write_bytes(b'Owner edited during interruption.\n')
        self.assertEqual(self.call('proposal.recover')['error']['code'], 'conflict')
        self.assertEqual(self.doc.read_bytes(), b'Owner edited during interruption.\n')
        self.assertEqual(self.call('store.inspect')['error']['code'], 'conflict')

    def test_invalid_stage_leaves_no_pending_state_or_cursor(self):
        args = self.stage_args(1)
        args['output'] = '{"schemaVersion":1,"edits":"invalid"}'
        self.assertEqual(self.call('proposal.record', **args)['error']['code'], 'invalid_request')
        self.assertEqual(self.ok('proposal.status', source=args['source']), {'status':'unseen'})
        self.assertFalse((self.root/'.essence-state').exists())

    def test_corrupt_journal_cannot_restore_different_images(self):
        pid = self.record(**self.stage_args(1))
        self.crash('proposal.approve', {'proposalId':pid}, 'after')
        path = self.root/'.essence-state/pending.json'
        event = json.loads(path.read_bytes())
        event['files']['landscape:orchard'].reverse()
        path.write_text(json.dumps(event))
        seen = self.doc.read_bytes()
        self.assertEqual(self.call('proposal.recover')['error']['code'], 'unsafe_store')
        self.assertEqual(self.doc.read_bytes(), seen)

    def test_private_state_does_not_hide_unsafe_links_from_inspection(self):
        self.record(**self.stage_args(1))
        state = self.root/'.essence-state'
        (state/'not-a-document').symlink_to(self.doc)
        self.assertEqual(self.call('store.inspect')['error']['code'], 'unsafe_store')


class OldStores(unittest.TestCase):
    """Stores written by the released engines 4.0.0 and 5.0.0, whose learning changed the portrait."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.saved = json.loads((protocol.ROOT / 'tests/fixtures/old-stores.json').read_text())

    def open(self, version, name):
        self.root = self.home / version / name
        for path, text in self.saved[version][name].items():
            file = self.root / path
            file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            file.write_text(text)
            file.chmod(0o600)
        for folder in (self.root, self.root / '.essence-state'):
            folder.chmod(0o700)
        self.doc = self.root / 'portrait.md'

    def call(self, op, **args):
        return protocol.call(op, dict(path=str(self.root), **args))

    def ok(self, op, **args):
        reply = self.call(op, **args)
        self.assertTrue(reply['ok'], reply)
        return reply['result']

    def test_a_record_that_changed_the_portrait_is_read_reviewed_and_undone(self):
        for version, name in (('4.0.0', 'approved'), ('5.0.0', 'grammar1'), ('5.0.0', 'fact'), ('5.0.0', 'landscape')):
            with self.subTest(version=version, name=name):
                self.open(version, name)
                stamp = self.root / 'portrait.md.sha256'
                left = stamp.read_bytes() if stamp.exists() else None
                self.assertNotEqual(self.doc.read_text(), self.saved['portrait'])
                item, = self.ok('proposal.list', profileId='demo')['items']
                self.assertEqual(item['status'], 'approved')
                review = self.ok('proposal.review', proposalId=item['proposalId'])['changes']
                self.assertIn(review[-1]['after'], self.doc.read_text())
                tid = self.ok('history.list', profileId='demo')['items'][0]['transactionId']
                preview = self.ok('history.previewUndo', transactionId=tid)['changes']
                self.assertEqual([c['before'] for c in preview], [c['after'] for c in review])
                self.ok('history.undo', transactionId=tid)
                self.assertEqual(self.doc.read_text(), self.saved['portrait'])
                self.assertFalse((self.root / 'landscapes/pastry.md').exists())
                self.assertEqual(stamp.read_bytes() if stamp.exists() else None, left)

    def test_a_portrait_change_still_waiting_can_be_rejected_but_not_approved(self):
        for version, count in (('4.0.0', 1), ('5.0.0', 2)):
            with self.subTest(version=version):
                self.open(version, 'pending')
                items = self.ok('proposal.list', profileId='demo')['items']
                self.assertEqual([i['status'] for i in items], ['pending'] * count)
                if version == '5.0.0':
                    waiting = self.ok('learning.pendingFacts', profileId='demo')['sections']
                    self.assertEqual([f['text'] for f in waiting['active-context']], ['Maybe the demo moves to Tuesday.'])
                    self.assertTrue(self.ok('proposal.status', source=items[0]['source'])['held'])
                for item in items:
                    self.assertTrue(self.ok('proposal.review', proposalId=item['proposalId'])['changes'])
                    error = self.call('proposal.approve', proposalId=item['proposalId'])['error']
                    self.assertEqual(error, {'code': 'refused', 'message':
                                             'The proposal was refused: learning no longer changes the portrait.'})
                    self.assertEqual(self.ok('proposal.reject', proposalId=item['proposalId'])['status'], 'rejected')
                self.assertEqual(self.doc.read_text(), self.saved['portrait'])
