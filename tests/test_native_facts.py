"""Facts runs (facts: 1) and "remember this": the exact words become a card once, and repeated memory is hidden."""
import json
import tempfile
import unittest
from pathlib import Path

import test_native_proposals as protocol

MODEL = dict(provider='fixture', id='example')


class Facts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'store'
        self.ok('store.create', scope='personal')
        protocol.orchard(self.root)
        self.portrait = (self.root / 'portrait.md').read_bytes()
        self.addCleanup(lambda: self.assertEqual((self.root / 'portrait.md').read_bytes(), self.portrait))
        self.start = 0

    def call(self, op, **args):
        return protocol.call(op, dict(path=str(self.root), **args))

    def ok(self, op, **args):
        reply = self.call(op, **args)
        self.assertTrue(reply['ok'], reply)
        return reply['result']

    def source(self, size):
        start, self.start = self.start, self.start + size
        return dict(profileId='demo', sessionId='one', branchId='main', start=start, end=start + size - 1,
                    firstId=f'm{start}', lastId=f'm{start + size - 1}')

    def prepare(self, messages, **extra):
        base = dict(source=self.source(len(messages)), model=MODEL, schemaVersion=2, facts=True,
                    targets=[dict(documentId='landscape:orchard'), dict(documentId='landscape:new')], **extra)
        prepared = self.ok('proposal.prepare', messages=messages, **base)
        prompt = json.loads(prepared['prompt'])
        answer = dict(schemaVersion=2, requestHash=prompt['requestHash'], edits=[], suggestions=[])
        return prompt, answer, dict(base, snapshotId=prepared['snapshotId'])

    def test_remember_this_becomes_a_card_once_and_learning_sees_the_message(self):
        words = 'Pears go out from `main` only:  ask   Rosa first.'
        messages = [dict(role='user', text=f'Remember this: {words}'), dict(role='assistant', text='Saved.')]
        entries = [dict(source=self.source(1), text=messages[0]['text']),
                   dict(source=self.source(1), text='Thanks, that is all.')]
        remember = lambda: self.ok('learning.remember', entries=entries, cards=True,
                                   actionLandscape='landscape:orchard')['saved']
        card = self.root / 'cards/orchard.md'
        self.assertEqual((remember(), remember()), (1, 0))
        self.assertEqual(card.read_text().count('\nPears go out from `main` only: ask Rosa first.\n'), 1)
        listed = self.ok('proposal.list', profileId='demo')['items']
        self.assertEqual((listed[0]['status'], listed[0]['labels']), ('approved', ['change']))
        self.ok('history.undo', transactionId=self.ok('history.list', profileId='demo')['items'][0]['transactionId'])
        self.assertFalse(card.exists())
        self.assertEqual(remember(), 0)  # Undone stays undone.
        for cards in (False, True):
            prompt, _, _ = self.prepare(messages, cards=cards)
            self.assertEqual(prompt['messages'][0], messages[0])

    def test_remember_this_without_cards_is_refused(self):
        entries = [dict(source=self.source(1), text='Remember this: the pears are for Rosa.')]
        for extra in ({}, {'cards': False}):
            error = self.call('learning.remember', entries=entries, **extra)['error']
            self.assertEqual(error, {'code': 'refused', 'message':
                                     'The proposal was refused: remember this is saved as a card, send cards true.'})

    def test_the_answer_holds_no_facts_and_is_checked_against_the_messages(self):
        messages = [dict(role='user', text='The pears go to Rosa.')]
        prompt, answer, args = self.prepare(messages)
        self.assertEqual({t['documentId'] for t in prompt['targets']}, {'landscape:orchard', 'landscape:new'})
        fact = dict(message=0, sectionId='episodes', kind='change', span=messages[0]['text'], conflicts=None)
        for output, sent, code in ((dict(answer, facts=[fact]), messages, 'invalid_request'),
                                   (answer, [dict(role='user', text='Other words.')], 'conflict')):
            reply = self.call('proposal.record', output=json.dumps(output), messages=sent, **args)
            self.assertEqual(reply['error']['code'], code)
        self.assertEqual(self.call('proposal.record', output=json.dumps(answer), **args)['error']['code'],
                         'invalid_request')
        self.ok('proposal.record', output=json.dumps(answer), messages=messages, **args)

    def test_no_prompt_offers_facts_or_portrait_edits(self):
        for extra in ({}, {'cards': True}):
            base = dict(source=self.source(1), model=MODEL, schemaVersion=2, facts=True, **extra)
            system = self.ok('proposal.prepare', messages=[dict(role='user', text='Hi.')],
                             targets=[dict(documentId='landscape:new')], **base)['system']
            self.assertNotIn('"facts"', system)
            self.assertNotIn('portrait', system)

    def test_every_prompt_leaves_out_lessons_about_the_agents_behavior(self):
        for extra in ({}, {'cards': True}):
            base = dict(source=self.source(1), model=MODEL, schemaVersion=2, targets=[dict(documentId='landscape:orchard')],
                        messages=[dict(role='user', text='Hi.')], facts=True, **extra)
            plain = self.ok('proposal.prepare', **base)
            self.assertIn('Leave out any lesson about how the agent behaves with its person', plain['system'])
            for action in ('landscape:orchard', 'landscape:gone', None):  # Accepted from older hosts and ignored.
                self.assertEqual(self.ok('proposal.prepare', actionLandscape=action, **base), plain)

    def test_memory_the_agent_repeats_is_left_out_of_the_model_view(self):
        told = 'Rosa hung the pear lanterns by the gate last winter.'
        stories = self.root / 'stories.md'
        stories.write_text(f'# Stories\n\n{told}\n')
        stories.chmod(0o600)
        turn = [dict(role='user', text='What do you remember?'),
                dict(role='assistant', text=f'{told} I also moved the ladder to the shed today.')]
        view = self.prepare(turn)[0]['messages'][1]['text']
        self.assertNotIn('lanterns', view)
        self.assertIn('I also moved the ladder to the shed today.', view)


if __name__ == '__main__':
    unittest.main()
