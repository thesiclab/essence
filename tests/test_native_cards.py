"""Cards and history (cards: 1): what a message brings, dates and ages, rules before an act, and learning into cards."""
import datetime
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

import test_native_proposals as protocol

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import essence_cards as cards
import essence_hooks as hooks
import essence_learning as learning
import essence_ranking as ranking

NOW = datetime.datetime.now()
AGO = (NOW - datetime.timedelta(days=9, minutes=5)).strftime('%Y-%m-%d %H:%M')
PAGE = ('# {title}\n\nLast updated: 2026-01-02\nTriggers: {triggers}\n\n## What it is\n\nAn area.\n\n## Now\n\n'
        '- {ago} Things are fine.\n\n## Strokes\n\n{strokes}\n\n## Cards\n\n{titles}\n')
MODEL = dict(provider='fixture', id='example')


class Cards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'store'
        self.ok('store.create', scope='personal')
        (self.root / 'cards').mkdir(mode=0o700)
        self.page('home-network', 'network, router, vpn, tv, server', '- Stroke: move a device off the VPN '
                  '(strokes/vpn-route.md)', '- Guest access')
        self.page('money', 'budget, bill, invoice, server')
        self.page('garden', 'tomato, seeds, install, server')
        self.page('rules', 'manners', titles='- Short answers')
        self.write('cards/home-network.md', '# Cards: home-network\n\n## Guest access\nWords: wifi, guests, password\n'
                   f'Updated: {AGO}\nVisitors use the second network.\n')
        self.write('cards/rules.md', '# Cards: rules\n\n## Short answers\nWords: short, answer\nUpdated: 2026-01-02\n'
                   'Count: 2\nKeep answers short.\n\n## Read before a merge\nWords: merge\nUpdated: 2026-01-02 10:00\n'
                   'Before: merge\nRead the whole diff first.\n')
        self.start = 0

    def page(self, slug, triggers, strokes='- none', titles=''):
        self.write(f'landscapes/{slug}.md', PAGE.format(title=slug, triggers=triggers, strokes=strokes, titles=titles,
                                                       ago=AGO))

    def write(self, name, text):
        path = self.root / name
        path.write_text(text)
        path.chmod(0o600)

    def read(self, name):
        return (self.root / name).read_text()

    def ok(self, op, **args):
        reply = protocol.call(op, dict(path=str(self.root), **args))
        self.assertTrue(reply['ok'], reply)
        return reply['result']

    def pick(self, query):
        items = self.ok('context.select', event='input', query=query, budgetBytes=20_480, cards=True)['items']
        return {i['id']: i for i in items}

    def learn(self, *found, target='landscape:rules', edits=()):
        """One automatic cards run with a fake model that answers `found` for one target. Returns (target, reply)."""
        self.start += 1
        messages = [dict(role='user', text='Say it in two lines.')]
        base = dict(model=MODEL, schemaVersion=2, facts=True, cards=True, actionLandscape='landscape:rules',
                    source=dict(profileId='demo', sessionId='one', branchId='main', start=self.start, end=self.start,
                                firstId=f'm{self.start}', lastId=f'm{self.start}'),
                    targets=[dict(documentId=target), dict(documentId='landscape:new')])
        prepared = self.ok('proposal.prepare', messages=messages, **base)
        prompt = json.loads(prepared['prompt'])
        seen = {t['documentId']: t for t in prompt['targets']}
        changes = [dict(documentId=target, baseHash=seen[target]['baseHash'], reason='The person said so.', **e)
                   for e in [*({'card': c} for c in found), *edits]]
        output = dict(schemaVersion=2, requestHash=prompt['requestHash'], edits=changes, suggestions=[])
        reply = self.ok('proposal.record', snapshotId=prepared['snapshotId'], output=json.dumps(output),
                        messages=messages, **base)
        self.ok('proposal.approve', proposalId=reply['proposalId'])
        return seen[target], reply

    def test_a_message_brings_the_page_it_is_about_whole_with_its_strokes(self):
        items = self.pick('please take the TV off the VPN')
        self.assertEqual(list(items), ['landscape:home-network'])
        page = items['landscape:home-network']
        self.assertFalse(page['omitted'])
        self.assertIn('strokes/vpn-route.md', page['text'])
        self.assertIn(f'- {AGO} (written 9 days ago) Things are fine.', page['text'])

    def test_a_pasted_log_brings_at_most_one_page_and_a_shared_word_alone_brings_none(self):
        log = '\n'.join(f'npm info install step {n}: server router budget module {n} resolved' for n in range(200))
        self.assertEqual(sum(i.startswith('landscape:') for i in self.pick(log)), 1)
        self.page('music', 'songs, server')
        self.assertEqual(self.pick('the server restarted'), {})
        self.assertEqual(self.pick('good morning'), {})

    def test_a_named_page_beats_an_everyday_word(self):
        self.page('orchard', 'PEAR-17, pick up the crates')
        self.page('kitchen', 'things')  # Every page says that things are fine.
        self.assertEqual(list(self.pick('how are things with PEAR-17?')), ['landscape:orchard'])
        self.assertEqual(self.pick('how are things?'), {})

    def test_a_message_that_fits_nothing_brings_no_page(self):
        self.assertEqual(self.pick('nice weather today'), {})

    def test_a_long_line_is_cut_into_parts_quickly_and_a_quoted_question_still_splits(self):
        started = time.perf_counter()
        ranking.parts(('me@host:' * 2000)[:16_000])
        ranking.parts('is it done?' + ' ' * 8000 + 'maybe')
        self.assertLess(time.perf_counter() - started, 1)
        self.assertEqual([(kind, text.strip()) for kind, text in ranking.parts(
            'Shall I prune the pear trees?  yes', ['Shall I prune the pear trees?'])],
            [('quoted', 'Shall I prune the pear trees?'), ('typed', 'yes')])

    def test_a_shortlist_comes_with_descriptions_and_the_host_can_choose_from_it(self):
        self.page('orchard', 'pears\nAbout: The fruit trees and who prunes them.')
        def select(query, **args):
            return self.ok('context.select', event='input', query=query, budgetBytes=20_480, cards=True, **args)
        talk = [dict(role='user', text='the router is down'), dict(role='assistant', text='The pears are ripe.')]
        first = select('is it done?', shortlist=True, conversation=talk)
        # The message names nothing itself, so the ranking alone shows no page.
        self.assertEqual(first['items'], [])
        self.assertEqual(first['shortlist'], [
            dict(id='landscape:home-network', about='home-network'),
            dict(id='landscape:orchard', about='The fruit trees and who prunes them.')])
        again = select('is it done?', shortlist=True, conversation=talk, counts=first['counts'])
        self.assertEqual(again, dict(items=[], omittedIds=[], shortlist=first['shortlist']))
        self.page('orchard', 'plums')
        changed = select('is it done?', shortlist=True, conversation=talk, counts=first['counts'])
        self.assertEqual([p['id'] for p in changed['shortlist']], ['landscape:home-network'])
        self.assertIn('counts', changed)
        self.assertEqual([i['id'] for i in select('is it done?', landscape='landscape:orchard')['items']],
                         ['landscape:orchard'])

    def test_a_word_line_finds_a_card_whose_text_says_it_differently(self):
        items = self.pick('what is the wifi for guests?')
        self.assertIn('Visitors use the second network.', items['cards:home-network']['text'])
        self.assertIn(f'Updated: {AGO} (written 9 days ago)', items['cards:home-network']['text'])
        hit = self.ok('browse.search', query='wifi')['items'][0]
        self.assertEqual((hit['id'], hit['section']), ('cards:home-network', 'Guest access'))
        self.assertIn('Visitors', self.ok('browse.read', id='cards:home-network')['text'])

    def test_at_most_five_cards_and_only_the_start_of_a_long_page(self):
        self.write('cards/garden.md', ''.join(f'## Bed {n}\nWords: tomato\nUpdated: 2026-01-02\nBed {n}.\n\n'
                                              for n in range(9)))
        self.write('landscapes/garden.md', self.read('landscapes/garden.md') + 'Long line.\n' * 1000)
        items = self.pick('tomato')
        self.assertEqual(items['cards:garden']['text'].count('## Bed'), 5)
        self.assertTrue(items['landscape:garden']['omitted'])
        self.assertLessEqual(len(items['landscape:garden']['text']), 3072)

    def test_rules_for_a_moment(self):
        self.assertIn('Read the whole diff', self.ok('cards.before', command='gh pr merge 12 --squash')['cards'][0]['text'])
        self.assertEqual(self.ok('cards.before', before='build')['cards'], [])
        for command in ('git merge main', 'echo "gh pr merge 12"', 'gh pr view 12 --json mergeable'):
            self.assertFalse(hooks.merges(command), command)
        for command in ('if [ "$c" = success ]; then gh pr merge 1; fi', 'for n in 7 8; do my-gh pr merge $n; done',
                        'if false; then echo no; else gh pr merge 1; fi', '[ -n "$c" ] && { gh pr merge 1; }',
                        'm(){ gh pr merge $1; }; m 4', 'case "$s" in OPEN*) gh pr merge 1;; esac',
                        'case "$s" in *FAIL*) echo no;; "OPEN main "*) gh pr merge 1;; esac',
                        'GH_TOKEN="$(get-key "my key" token)" gh pr merge 1', "GH_TOKEN='a b' gh pr merge 1"):
            self.assertTrue(hooks.merges(command), command)
        for command in ('echo "then gh pr merge 12"', 'X="then gh pr merge 1" true', 'git log --grep "do gh pr merge"'):
            self.assertFalse(hooks.merges(command), command)
        for command in ('cd x && my-gh pr merge 12', 'gh -R a/b pr merge 12', 'gh api -X PUT repos/a/b/pulls/3/merge'):
            self.assertTrue(hooks.merges(command), command)

    def test_learning_the_same_lesson_counts_it(self):
        seen, _ = self.learn(dict(kind='same', old='Short answers'))
        self.assertNotIn('actionRules', seen)  # The host sent actionLandscape: accepted and ignored.
        self.assertEqual([c['title'] for c in seen['cards']], ['Short answers', 'Read before a merge'])
        card = cards.parse(self.read('cards/rules.md'))[0]
        self.assertEqual((card.count, card.text), (3, 'Keep answers short.'))
        self.assertTrue(card.updated.startswith(NOW.strftime('%Y-')) and card.updated > '2026-01-03')
        self.assertFalse((self.root / 'history').exists())

    def test_repeated_lesson_increments_count_with_a_remark_and_undo_restores_it(self):
        path = self.root / 'cards/rules.md'
        before = path.read_text().replace('Count: 2', 'Count: 4 (checked)')
        path.write_text(before)
        self.learn(dict(kind='same', old='Short answers'))
        saved = path.read_text()
        self.assertIn('Count: 5\n', saved)
        self.assertIn('Keep answers short.', saved)
        self.assertNotIn('checked', saved)
        undo = self.ok('history.list', profileId='demo')['items'][0]['transactionId']
        self.ok('history.undo', transactionId=undo)
        self.assertEqual(path.read_text(), before)

    def test_count_requires_a_complete_number_before_a_remark(self):
        for value, expected in (('4 (checked)', 4), ('4', 4), ('4 notes', 4), ('4notes', None),
                                ('not a count', None), ('1234567', None)):
            with self.subTest(value=value):
                text = f'## Lesson\nWords: lesson\nUpdated: 2026-01-02\nCount: {value}\nA fact.\n'
                self.assertEqual(cards.parse(text)[0].count, expected)

    def test_learning_a_contradiction_replaces_the_card_and_keeps_the_old_one_in_history(self):
        self.learn(dict(kind='replace', old='Short answers', title='Long answers', words=['long', 'answer'],
                        text='Explain every step.'))
        held = cards.parse(self.read('cards/rules.md'))
        self.assertEqual([c.title for c in held], ['Long answers', 'Read before a merge'])
        history = self.read('history/rules.md')
        self.assertRegex(history, r'\nReplaced: \d{4}-\d\d-\d\d \d\d:\d\d\n## Short answers\n')
        self.assertIn('Keep answers short.', history)
        self.assertTrue(self.read('landscapes/rules.md').endswith('## Cards\n\n- Long answers\n'))
        self.assertIn('Keep answers', self.ok('browse.read', id='history:rules')['text'])
        undo = self.ok('history.list', profileId='demo')['items'][0]['transactionId']
        self.ok('history.undo', transactionId=undo)
        self.assertIn('Keep answers short.', self.read('cards/rules.md'))
        self.assertFalse((self.root / 'history/rules.md').exists())

    def test_learning_adds_no_before_line_and_keeps_one_that_is_there(self):
        words = dict(words=['merge'], text='Read it all.')
        self.learn(dict(kind='new', title='Check the oven', before='build', **words),
                   dict(kind='replace', old='Read before a merge', title='Read first', before='orders', **words))
        held = {c.title: c.before for c in cards.parse(self.read('cards/rules.md'))}
        self.assertEqual(held, {'Short answers': None, 'Read first': 'merge', 'Check the oven': None})

    def test_learning_something_new_adds_a_card_and_dates_a_now_line(self):
        self.learn(dict(kind='new', title='Seed order', words=['seeds', 'shop'], text='Order in March.'),
                   target='landscape:garden',
                   edits=[dict(append='- Seeds arrived.', heading='## Now'),
                          dict(replace=dict(old='Things are fine.', new='The beds are full.'))])
        card = cards.parse(self.read('cards/garden.md'))[0]
        self.assertEqual((card.title, card.words, card.count), ('Seed order', ['seeds', 'shop'], None))
        self.assertRegex(card.updated, r'^\d{4}-\d\d-\d\d \d\d:\d\d$')
        page = self.read('landscapes/garden.md')
        self.assertIn('## Cards\n\n- Seed order\n', page.replace('\n\n\n', '\n\n'))
        self.assertRegex(page, r'\n- \d{4}-\d\d-\d\d \d\d:\d\d Seeds arrived\.\n')
        self.assertRegex(page, r'\n- \d{4}-\d\d-\d\d \d\d:\d\d The beds are full\.\n')
        self.assertNotIn(AGO, page)
        self.assertIn(f'\n- {AGO} Things are fine.\n', self.read('history/garden.md'))
        self.assertNotIn('Last updated: 2026-01-02', page)

    def test_a_card_text_that_would_damage_the_file_is_refused(self):
        card = dict(kind='new', title='Eggs', words=['eggs'], text='Four a day.')
        checked = lambda **kw: learning.checked_card({**card, **kw})
        checked()
        for bad in (dict(text='Count: four eggs a day'), dict(text='\nBefore: noon\nmore'), dict(text='a\u2028## b'),
                    dict(text='a\u0085## b'), dict(title='a\u2028b'), dict(title='a\u2029b'), dict(title='a\u0085b'),
                    dict(words=['a\u2028b'])):
            with self.assertRaises(learning.schema.Invalid, msg=bad):
                checked(**bad)

    def test_a_long_card_can_be_corrected_as_a_whole(self):
        text = '\n'.join(f'- Rule {n}: check the oven before the bread goes in.' for n in range(48))
        self.assertGreater(len(text), 2_400)
        self.learn(dict(kind='replace', old='Short answers', title='Short answers', words=['short'], text=text))
        self.assertEqual(cards.parse(self.read('cards/rules.md'))[0].text, text)

    def test_remember_this_without_a_place_is_reported_and_not_saved(self):
        def remember(n, text, **kw):
            source = dict(profileId='demo', sessionId='two', branchId='main', start=n, end=n, firstId=f'r{n}', lastId=f'r{n}')
            return self.ok('learning.remember', entries=[dict(source=source, text='Remember this: ' + text)], cards=True, **kw)
        before = self.read('portrait.md')
        self.assertEqual(remember(1, 'always greet me first.'), dict(
            saved=0, refused=0, unsaved=[dict(text='always greet me first.', reason='no-landscape')]))
        self.assertEqual(remember(2, 'Count: the eggs.', actionLandscape='landscape:rules'), dict(
            saved=0, refused=1, unsaved=[dict(text='Count: the eggs.', reason='refused')]))
        self.assertEqual(self.read('portrait.md'), before)

    def test_learning_something_unclear_changes_nothing_and_asks(self):
        before = self.read('cards/rules.md')
        _, reply = self.learn(dict(kind='unclear', old='Short answers', text='Wanted a long answer today.'))
        self.assertEqual(reply['ask'], [dict(documentId='landscape:rules', title='Short answers',
                                             text='Wanted a long answer today.')])
        self.assertEqual(self.read('cards/rules.md'), before)

    def test_remember_this_becomes_a_card_of_the_landscape_it_is_about(self):
        def remember(n, text):
            source = dict(profileId='demo', sessionId='two', branchId='main', start=n, end=n, firstId=f'r{n}', lastId=f'r{n}')
            return self.ok('learning.remember', cards=True, actionLandscape='landscape:rules',
                           entries=[dict(source=source, text=text)])['saved']
        self.assertEqual(remember(1, 'Remember this: the router sits in the hall.'), 1)
        self.assertEqual(remember(2, 'Remember this: always greet me first.'), 1)
        self.assertEqual(remember(3, 'Remember this: always greet me first.'), 0)
        self.assertIn('the router sits in the hall.', self.read('cards/home-network.md'))
        self.assertIn('always greet me first.', self.read('cards/rules.md'))
        self.assertNotIn('greet me', self.read('portrait.md'))


if __name__ == '__main__':
    unittest.main()
