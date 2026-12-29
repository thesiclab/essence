"""Exercise the installed companion over its public transport, without a provider."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check(package, version):
    entry = package / 'scripts/essence-protocol.py'
    for name in ('onboarding', 'synthesis', 'content'):
        json.loads((package / 'contracts/v1' / (name + '.json')).read_bytes())

    with tempfile.TemporaryDirectory(dir=Path.home()) as temp:
        root = Path(temp) / 'native'

        def call(op, **args):
            if op != 'describe':
                args['path'] = str(root)
            q = {'v': 1, 'id': 'release', 'op': op, 'args': args}
            p = subprocess.run([sys.executable, '-I', '-S', entry], input=json.dumps(q),
                               capture_output=True, check=True, text=True, timeout=10, cwd=temp)
            r = json.loads(p.stdout)
            require(r.get('v') == 1 and r.get('id') == 'release' and r.get('ok') is True,
                    f'{op}: {r.get("error", {}).get("code", "invalid response")}')
            return r['result']

        info = call('describe')
        require(info['packageVersion'] == version and info['protocol']['major'] == 1,
                'packed engine and manifest versions disagree')
        for name in ('store', 'browse', 'context', 'sketch', 'synthesis', 'proposal', 'history', 'check'):
            require(info['capabilities'].get(name, 0) >= 1, f'packed engine does not support {name} v1')
        call('store.create', scope='work')
        landscape = call('browse.create', kind='landscape', slug='orchard', title='Orchard', triggers=['pear'])
        items = call('context.select', event='input', query='pear')['items']
        require([item['id'] for item in items] == [landscape['id']], 'triggered memory not selected')
        call('sketch.append', text='Unrelated orchard note.')
        note = call('sketch.append', text='Packed companion note.')
        hit = call('browse.read', id=note['id'], query='companion')['text']
        require('Packed companion note.' in hit and 'Unrelated orchard note.' not in hit,
                'month search did not filter the appended notes')
        require(not call('browse.read', id=note['id'], query='no-such-sketch-marker')['text'],
                'absent search term returned sketch text')
        rules = call('check.list')
        rule = next(rule for rule in rules['rules'] if rule['id'] == 'sign-off')
        require(not rule['enabled'], 'fresh native rules must be off')
        call('check.set', id=rule['id'], enabled=True, baseHash=rules['baseHash'])
        outcome = call('check.evaluate', enabledIds=[rule['id']], reply='Good night!', userText='Tell me about pears.')
        require(outcome['fired']['id'] == rule['id'], 'packaged rule evaluator did not fire')

        fixture = json.loads((package / 'contracts/v1/synthesis.json').read_bytes())
        args = dict(fixture['fixtures'][0]['request']['args'])
        args.pop('path')
        prepared = call('proposal.prepare', **args)
        args.pop('messages')
        change = fixture['modelOutput']
        prompt = json.loads(prepared['prompt'])
        change['requestHash'] = prompt['requestHash']
        change['edits'][0]['baseHash'] = prompt['targets'][0]['baseHash']
        proposal = call('proposal.record', **args, snapshotId=prepared['snapshotId'], output=json.dumps(change))
        review = call('proposal.review', proposalId=proposal['proposalId'])
        require(review['status'] == 'pending' and review['changes'][0]['after'] == change['edits'][0]['append'],
                'recorded proposal is not the reviewable change')
        original = call('browse.read', id=landscape['id'])['baseHash']
        call('proposal.approve', proposalId=proposal['proposalId'])
        require(change['edits'][0]['append'] in call('browse.read', id=landscape['id'])['text'], 'approval was not applied')
        transaction = call('history.list', profileId=args['source']['profileId'])['items'][0]
        preview = call('history.previewUndo', transactionId=transaction['transactionId'])
        require(preview['changes'][0]['before'] == review['changes'][0]['after'], 'undo preview does not match the edit')
        call('history.undo', transactionId=transaction['transactionId'])
        require(call('browse.read', id=landscape['id'])['baseHash'] == original, 'undo did not restore the landscape')
        stroke = '# Stroke: Water the pears\n\n1. Wait ten minutes.\n'
        saved = call('memory.save', id='stroke:water', reason='A release check.', create=stroke)
        require(call('browse.read', id='stroke:water')['text'] == stroke, 'memory.save did not write the stroke')
        call('history.undo', transactionId=saved['transactionId'])
        require(not call('browse.list', kind='stroke')['items'], 'undo did not take the new stroke back')
        portrait = call('browse.read', id='portrait')
        named = call('portrait.setName', name='Alex')
        call('history.undo', transactionId=named['transactionId'])
        require(call('browse.read', id='portrait') == portrait, 'undo did not restore the portrait')


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve(), sys.argv[2])
