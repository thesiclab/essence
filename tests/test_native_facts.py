"""Facts runs (facts: 1): remember this, one quoted fact per user message, labels, pending conflicts, echoes."""
import json
import tempfile
import unittest
from pathlib import Path

import test_native_proposals as protocol

TARGETS = [dict(documentId='portrait', sectionId=s) for s in ('communication', 'active-context', 'lessons',
                                                             'landscapes')] + [dict(documentId='landscape:new')]
MODEL = dict(provider='fixture', id='example')


class Facts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'store'
        self.ok('store.create', scope='personal')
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

    def run_facts(self, messages, answer, op='proposal.record'):
        """Prepare a facts run, let answer(prompt) give the facts, record it. Returns (prompt, reply)."""
        base = dict(source=self.source(len(messages)), model=MODEL, targets=TARGETS, schemaVersion=2, facts=True)
        prepared = self.ok('proposal.prepare', messages=messages, **base)
        prompt = json.loads(prepared['prompt'])
        output = dict(schemaVersion=2, requestHash=prompt['requestHash'], edits=[], suggestions=[],
                      facts=answer(prompt))
        return prompt, self.call(op, snapshotId=prepared['snapshotId'], output=json.dumps(output),
                                 messages=messages, **base)

    def fact(self, message, span, kind='change', section='active-context', conflicts=None):
        return dict(message=message, sectionId=section, kind=kind, span=span, conflicts=conflicts)

    def portrait(self):
        return (self.root / 'portrait.md').read_text()

    def test_remember_this_saves_the_exact_words_once_and_hides_them_from_the_model(self):
        words = 'Deploys go out from `main` only:  ask   Rosa first.'
        messages = [dict(role='user', text=f'Remember this: {words}'), dict(role='assistant', text='Saved.')]
        entries = [dict(source=self.source(1), text=messages[0]['text']),
                   dict(source=self.source(1), text='Thanks, that is all.')]
        self.assertEqual(self.ok('learning.remember', entries=entries)['saved'], 1)
        self.assertEqual(self.ok('learning.remember', entries=entries)['saved'], 0)
        self.assertEqual(self.portrait().count('- Deploys go out from `main` only: ask Rosa first.\n'), 1)
        listed = self.ok('proposal.list', profileId='demo')['items']
        self.assertEqual((listed[0]['status'], listed[0]['labels']), ('approved', ['change']))
        undo = self.ok('history.list', profileId='demo')['items'][0]['transactionId']
        self.ok('history.undo', transactionId=undo)
        self.assertNotIn('ask Rosa', self.portrait())
        self.assertEqual(self.ok('learning.remember', entries=entries)['saved'], 0)  # undone stays undone
        # The model never sees the message, and cannot learn it a second time.
        prompt, reply = self.run_facts(messages, lambda p: [self.fact(0, words)])
        self.assertNotIn(words, json.dumps(prompt))
        self.assertEqual(reply['result']['factsSkipped'], [{'fact': 0, 'reason': 'saved as remember this'}])
        self.assertEqual(self.ok('learning.remember', entries=[dict(source=self.source(1), text='remember this')])
                         ['saved'], 0)

    def test_each_fact_quotes_its_own_user_message_once(self):
        messages = [dict(role='user', text='The orchard app ships on Friday. Thanks!'),
                    dict(role='assistant', text='The pear API needs a token.'),
                    dict(role='user', text='I prefer short answers except on Fridays.'),
                    dict(role='user', text='Ok.')]
        _, reply = self.run_facts(messages, lambda p: [
            self.fact(0, 'The orchard app ships on Friday.'),
            self.fact(1, 'The pear API needs a token.'),
            self.fact(2, 'I prefer short answers', section='communication')])
        result = reply['result']
        self.assertEqual(result['factsSkipped'], [{'fact': 1, 'reason': 'not a user message'},
                                                  {'fact': 2, 'reason': 'quote not found in the message'}])
        self.ok('proposal.approve', proposalId=result['proposalId'])
        self.assertIn('- The orchard app ships on Friday.\n', self.portrait())
        self.assertNotIn('pear API', self.portrait())
        _, twice = self.run_facts(messages[:1], lambda p: [self.fact(0, 'The orchard app ships on Friday.'),
                                                           self.fact(0, 'Thanks!')])
        self.assertEqual(twice['error']['code'], 'invalid_request')  # more facts than user messages
        _, again = self.run_facts(messages[:1] * 2, lambda p: [self.fact(0, 'Thanks!'), self.fact(0, 'Thanks!')])
        self.assertEqual(again['result']['factsSkipped'], [{'fact': 1, 'reason': 'one fact per user message'}])

    def test_the_portrait_changes_only_through_quoted_facts(self):
        messages = [dict(role='user', text='Hi.')]
        base = dict(source=self.source(1), model=MODEL, targets=TARGETS, schemaVersion=2, facts=True)
        prepared = self.ok('proposal.prepare', messages=messages, **base)
        prompt = json.loads(prepared['prompt'])
        target = next(t for t in prompt['targets'] if t.get('sectionId') == 'communication')
        output = dict(schemaVersion=2, requestHash=prompt['requestHash'], suggestions=[], facts=[], edits=[
            dict(documentId='portrait', sectionId='communication', baseHash=target['baseHash'],
                 reason='Model idea.', append='The person likes long reports.')])
        reply = self.call('proposal.record', snapshotId=prepared['snapshotId'], output=json.dumps(output),
                          messages=messages, **base)
        self.assertEqual(reply['error']['code'], 'invalid_request')

    def test_labels_and_only_ambiguous_facts_wait(self):
        messages = [dict(role='user', text='The release train leaves on Thursdays.'), dict(role='assistant', text='Ok.'),
                    dict(role='user', text='Correction: the bakery opens at seven.'), dict(role='assistant', text='Ok.'),
                    dict(role='user', text='Maybe the demo moves to Tuesday.')]
        _, reply = self.run_facts(messages, lambda p: [
            self.fact(0, 'The release train leaves on Thursdays.'),
            self.fact(2, 'the bakery opens at seven.', kind='correction'),
            self.fact(4, 'Maybe the demo moves to Tuesday.', kind='ambiguous')])
        result = reply['result']
        self.assertEqual([(f['label'], f['held']) for f in result['facts']],
                         [('change', False), ('correction', False), ('ambiguous', True)])
        held = result['facts'][2]['proposalId']
        self.assertNotEqual(held, result['proposalId'])
        listed = {i['proposalId']: i['labels'] for i in self.ok('proposal.list', profileId='demo')['items']}
        self.assertEqual(listed, {result['proposalId']: ['change', 'correction'], held: ['ambiguous']})
        self.ok('proposal.approve', proposalId=result['proposalId'])
        self.assertIn('- the bakery opens at seven.\n', self.portrait())
        self.assertNotIn('demo moves', self.portrait())
        self.assertTrue(self.ok('proposal.status', source=self.last_fact_source(held))['held'])
        self.ok('proposal.approve', proposalId=held)
        self.assertIn('- Maybe the demo moves to Tuesday.\n', self.portrait())
        # An approved fact undoes like any other change.
        undo = self.ok('history.list', profileId='demo')['items'][0]['transactionId']
        self.ok('history.undo', transactionId=undo)
        self.assertNotIn('demo moves', self.portrait())

    def last_fact_source(self, proposal):
        return next(i['source'] for i in self.ok('proposal.list', profileId='demo')['items']
                    if i['proposalId'] == proposal)

    def test_only_ambiguous_facts_make_the_range_itself_wait(self):
        messages = [dict(role='user', text='Maybe the demo moves to Tuesday.')]
        _, reply = self.run_facts(messages, lambda p: [self.fact(0, 'Maybe the demo moves to Tuesday.',
                                                                 kind='ambiguous')])
        result = reply['result']
        self.assertEqual((result['held'], result['facts'][0]['proposalId']), (True, result['proposalId']))

    def pending_fact(self):
        messages = [dict(role='user', text='Maybe the demo moves to Tuesday.')]
        _, reply = self.run_facts(messages, lambda p: [self.fact(0, messages[0]['text'], kind='ambiguous')])
        return reply['result']['facts'][0]['proposalId']

    def test_a_fact_that_contradicts_a_waiting_fact_waits_too(self):
        waiting = self.pending_fact()
        messages = [dict(role='user', text='The demo stays on Monday.')]

        def answer(prompt):
            target = next(t for t in prompt['targets'] if t.get('sectionId') == 'active-context')
            self.assertEqual(target['pending'], [{'id': waiting, 'text': 'Maybe the demo moves to Tuesday.'}])
            return [self.fact(0, 'The demo stays on Monday.', conflicts=waiting)]

        _, reply = self.run_facts(messages, answer)
        self.assertEqual([(f['label'], f['held']) for f in reply['result']['facts']], [('change', True)])
        self.assertTrue(reply['result']['held'])
        self.assertNotIn('Monday', self.portrait())

    def test_an_unrelated_fact_in_the_same_section_still_saves(self):
        waiting = self.pending_fact()
        messages = [dict(role='user', text='The orchard app ships on Friday.')]
        _, reply = self.run_facts(messages, lambda p: [self.fact(0, messages[0]['text'])])
        self.assertEqual([f['held'] for f in reply['result']['facts']], [False])
        self.ok('proposal.approve', proposalId=reply['result']['proposalId'])
        self.assertIn('- The orchard app ships on Friday.\n', self.portrait())
        # A conflict must name a fact that is really waiting in that section.
        _, wrong = self.run_facts([dict(role='user', text='I prefer tea.')], lambda p: [
            self.fact(0, 'I prefer tea.', section='communication', conflicts=waiting)])
        self.assertEqual(wrong['result']['factsSkipped'][0]['reason'],
                         'conflict names no pending fact in that section')

    def test_memory_the_agent_repeats_is_left_out_of_the_model_view(self):
        recalled = 'The bakery order runs every Friday morning at six.'
        self.ok('learning.remember', entries=[dict(source=self.source(1), text='Remember this: ' + recalled)])
        turn = [dict(role='user', text='What runs on Friday?'),
                dict(role='assistant', text=f'Your notes say the {recalled[4:]} I also moved the oven landscape to now.')]
        prompt, reply = self.run_facts(turn, lambda p: [self.fact(1, recalled)])
        self.assertNotIn(recalled[4:], json.dumps(prompt['messages']))
        self.assertIn('I also moved the oven landscape to now.', prompt['messages'][1]['text'])
        self.assertEqual(reply['result']['factsSkipped'][0]['reason'], 'not a user message')

    def test_older_runs_and_hosts_keep_working(self):
        caps = protocol.call('describe', {})['result']['capabilities']
        self.assertEqual(caps['facts'], 1)
        base = dict(source=self.source(1), model=MODEL, targets=TARGETS, schemaVersion=2)
        prepared = self.ok('proposal.prepare', messages=[dict(role='user', text='Hi.')], **base)
        self.assertNotIn('"facts"', prepared['system'])
        prompt = json.loads(prepared['prompt'])
        output = dict(schemaVersion=2, requestHash=prompt['requestHash'], edits=[], facts=[])
        reply = self.call('proposal.record', snapshotId=prepared['snapshotId'], output=json.dumps(output), **base)
        self.assertEqual(reply['error']['code'], 'invalid_request')


if __name__ == '__main__':
    unittest.main()
