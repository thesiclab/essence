"""Set ESSENCE_FALLBACK_6_0_0 and ESSENCE_FALLBACK_7_1_1 to the two released protocol scripts.
Each release gets a baseline and independent saved/undone stores for each editable kind. No existing store and no model is used.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_native_proposals as protocol


class Fallback(unittest.TestCase):
    def check_release(self, version):
        entry = os.environ.get('ESSENCE_FALLBACK_' + version.replace('.', '_'))
        if not entry:
            self.skipTest(f'Supply the released {version} protocol script')
        with tempfile.TemporaryDirectory() as temp:
            cases = [('baseline', False)] + [(k, undo) for k in ('landscape', 'stroke', 'month') for undo in (False, True)]
            for kind, undo in cases:
                with self.subTest(kind=kind, human_undo=undo):
                    store = Path(temp).resolve() / f'{kind}-{undo}'
                    def old(op, **args):
                        envelope = dict(v=1, id='fixture', op=op, args=args if op == 'describe' else dict(path=str(store), **args))
                        out = subprocess.check_output([sys.executable, '-ISB', entry], input=json.dumps(envelope),
                                                      cwd=temp, env={'HOME': temp, 'LC_ALL': 'C'}, text=True, timeout=8)
                        reply = json.loads(out)
                        self.assertTrue(reply['ok'], (op, reply))
                        return reply['result']
                    def candidate(op, **args):
                        reply = protocol.call(op, dict(path=str(store), **args))
                        self.assertTrue(reply['ok'], reply)
                        return reply['result']
                    self.assertEqual(old('describe')['packageVersion'], version)
                    old('store.create', scope='work')
                    protocol.orchard(store)
                    portrait = old('browse.read', id='portrait')
                    prior = old('browse.edit', id='portrait', baseHash=portrait['baseHash'],
                                text=portrait['text'] + '\nA synthetic earlier edit.\n')['transactionId']
                    if kind != 'baseline':
                        folder = {'month': 'sketchbook', 'stroke': 'strokes', 'landscape': 'landscapes'}[kind]
                        slug = old('sketch.append', text='Initial page.')['id'].split(':')[1] if kind == 'month' else 'fixture'
                        target = kind + ':' + slug
                        path = store / folder / (slug + '.md')
                        path.write_text('Synthetic note.\n')
                        path.chmod(0o600)
                        head = candidate('browse.read', id=target, human=True)
                        saved = candidate('browse.edit', id=target, human=True, baseHash=head['baseHash'], text='New note.\n')
                        self.assertEqual(old('browse.read', id=target)['text'], 'New note.\n')
                        self.assertEqual(old('history.list', profileId='demo')['items'], [])
                        if undo:
                            candidate('browse.edit', id=target, human=True, baseHash=saved['baseHash'], text=head['text'])
                    self.assertTrue(old('store.inspect')['writable'])
                    self.assertEqual(old('history.list', profileId='demo')['items'], [])
                    self.assertTrue(old('history.previewUndo', transactionId=prior)['changes'])
                    self.assertEqual(old('history.undo', transactionId=prior)['undoOf'], prior)
                    self.assertEqual(old('browse.read', id='portrait')['text'], portrait['text'])
                    args = protocol.WIRE['fixtures'][0]['request']['args'].copy()
                    del args['path']
                    ready = old('proposal.prepare', **args)
                    prompt = json.loads(ready['prompt'])
                    edit = dict(protocol.WIRE['modelOutput']['edits'][0], baseHash=prompt['targets'][0]['baseHash'])
                    del args['messages']
                    output = dict(schemaVersion=2, requestHash=prompt['requestHash'], edits=[edit])
                    proposal = old('proposal.record', **args, snapshotId=ready['snapshotId'], output=json.dumps(output))
                    self.assertEqual(old('proposal.approve', proposalId=proposal['proposalId'])['status'], 'approved')
                    self.assertIn(edit['append'], old('browse.read', id='landscape:orchard')['text'])
                    if kind != 'baseline':
                        self.assertEqual(old('browse.read', id=target)['text'], head['text'] if undo else 'New note.\n')

    def test_trailcam_5_pin(self):
        self.check_release('6.0.0')

    def test_trailcam_6_pin(self):
        self.check_release('7.1.1')
