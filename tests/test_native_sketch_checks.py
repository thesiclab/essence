"""Native sketch and check operations against disposable stores, never a user profile."""
import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import essence_checks as checks
import essence_sketch as sketch
import essence_store as store


class SketchChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / 'store'
        self.args = {'path': str(self.path)}
        store.create(dict(self.args, scope='personal'))
        self.book = self.path / 'sketchbook'

    def note(self, year, month, day, text):
        instant = datetime.datetime(year, month, day, 15, 30, tzinfo=datetime.timezone.utc)
        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return instant if tz else instant.replace(tzinfo=None)
        with patch.object(datetime, 'datetime', Clock), patch.dict('os.environ', ESSENCE_TZ='UTC'):
            return sketch.append(dict(self.args, text=text))

    def test_rollover_carries_only_latest_blocks_once_across_a_gap(self):
        jan = self.book / '2026-01.md'
        original = ('# Sketchbook 2026-01\n- 2026-01-03 10:00 UTC WORK LIST:\n  1. Old plan\n\n'
                    '- 2026-01-30 10:00 UTC WORK LIST:\n  1. Move seedlings\n\n'
                    '## PERSONAL OPEN LIST\n- Book class\n')
        jan.write_text(original)
        jan.chmod(0o600)
        self.assertEqual({'id': 'month:2026-03'}, self.note(2026, 3, 1, 'Measure the beds.'))
        self.note(2026, 3, 2, 'Sow seeds.\nWater.')
        march = (self.book / '2026-03.md').read_text()
        self.assertEqual(1, march.count('Move seedlings'))
        self.assertEqual(1, march.count('Book class'))
        self.assertNotIn('Old plan', march)
        self.assertIn('- 2026-03-01 15:30 UTC Measure the beds.\n', march)
        self.assertTrue(march.endswith('- 2026-03-02 15:30 UTC Sow seeds. Water.\n'))
        self.assertEqual(original, jan.read_text())
        self.assertFalse((self.book / 'current.md').is_symlink())

    def test_legacy_current_links_and_early_rotation(self):
        early = self.book / '2026-03-19.md'
        early.write_text('## OPEN LIST\n- Repair tray')
        early.chmod(0o600)
        link = self.book / 'current.md'
        link.symlink_to(early)  # absolute but in the book
        self.assertEqual({'id': 'month:2026-03-19'}, self.note(2026, 3, 20, 'Fix recorded.'))
        self.assertIn('Repair tray\n- 2026-03-20', early.read_text())
        before = early.read_bytes()
        self.note(2026, 4, 1, 'Take stock.')
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.book / '2026-04.md', link.resolve())
        self.assertIn('Repair tray', link.read_text())
        self.assertEqual(before, early.read_bytes())

    def test_stale_pointer_carries_the_newest_month(self):
        self.note(2026, 1, 20, 'Original page.')
        (self.book / 'current.md').symlink_to('2026-01.md')
        feb = self.book / '2026-02.md'
        feb.write_text('## OPEN LIST\n- Pick a planting date.\n')
        feb.chmod(0o600)
        self.note(2026, 3, 1, 'New season.')
        self.assertIn('Pick a planting date.', (self.book / 'current.md').read_text())

    def test_append_repairs_a_group_readable_month(self):
        self.note(2026, 1, 10, 'Original.')
        month = self.book / '2026-01.md'
        month.chmod(0o640)
        before = month.read_text()
        self.assertEqual({'id': 'month:2026-01'}, self.note(2026, 1, 11, 'A private follow-up.'))
        self.assertEqual(month.read_text(), before + '- 2026-01-11 15:30 UTC A private follow-up.\n')
        self.assertEqual(month.stat().st_mode & 0o777, 0o600)

    def test_busy_legacy_lock_does_not_create_next_month(self):
        self.note(2026, 1, 31, 'January.')
        with (self.book / '.lock').open('rb') as legacy, store.lock(legacy.fileno(), True):
            with self.assertRaises(store.StoreError) as err:
                self.note(2026, 2, 1, 'February.')
        self.assertEqual('conflict', err.exception.code)
        self.assertFalse((self.book / '2026-02.md').exists())

    def test_month_published_by_a_competing_writer_is_never_replaced(self):
        month = self.book / '2026-02.md'
        publish = sketch._publish
        def other_writer(*args, **kwargs):
            month.write_text('Already recorded.\n')
            return publish(*args, **kwargs)
        with patch.object(sketch, '_publish', other_writer), self.assertRaises(store.StoreError) as err:
            self.note(2026, 2, 1, 'Another append.')
        self.assertEqual('conflict', err.exception.code)
        self.assertEqual('Already recorded.\n', month.read_text())

    def test_fresh_month_needs_no_link_and_clock_rollback_does_not_edit_history(self):
        self.note(2026, 2, 1, 'First sketch.')
        with self.assertRaises(store.StoreError) as err:
            self.note(2026, 1, 31, 'Unexpected date.')
        self.assertEqual('conflict', err.exception.code)
        self.assertFalse((self.book / '2026-01.md').exists())
        self.assertFalse((self.book / 'current.md').is_symlink())

    def test_current_link_outside_book_refused_before_mutation(self):
        other = self.path.parent / '2026-01.md'
        other.write_text('Untouched')
        (self.book / 'current.md').symlink_to(other)
        with self.assertRaises(store.StoreError) as err:
            self.note(2026, 1, 1, 'No append.')
        self.assertEqual('unsafe_store', err.exception.code)
        self.assertEqual('Untouched', other.read_text())
        self.assertFalse((self.book / '2026-01.md').exists())

    def evaluate(self, ids, reply='Good night!', user='Thanks'):
        return checks.evaluate(dict(self.args, enabledIds=ids, reply=reply, userText=user))['fired']

    def test_switches_master_and_last_fired_wire_result(self):
        initial = checks.list_rules(self.args)
        self.assertTrue(all(not rule['enabled'] for rule in initial['rules'] if not rule.get('shipped')))
        self.assertIsNone(self.evaluate(['sign-off']))
        switch = dict(self.args, id='sign-off', enabled=True, baseHash=initial['baseHash'])
        active = checks.set_rule(switch)
        sample = next(rule for rule in initial['rules'] if rule['id'] == 'sign-off')['examples'][0]
        self.assertEqual('sign-off', self.evaluate(['sign-off'], reply=sample)['id'])
        with self.assertRaises(store.StoreError) as err:
            checks.set_rule(dict(switch, enabled=False))
        self.assertEqual('conflict', err.exception.code)
        fired = self.evaluate(['sign-off'])
        self.assertEqual('sign-off', fired['id'])
        self.assertIn('Good night', fired['reason'])
        self.assertIsNone(self.evaluate([]))  # profile master off
        self.assertIsNone(self.evaluate(['sign-off'], user='Good night.'))
        self.assertIsNone(self.evaluate(['sign-off'], reply='`Good night!`'))
        checks.set_rule(dict(switch, enabled=False, baseHash=active['baseHash']))
        self.assertIsNone(self.evaluate(['sign-off']))
        self.assertFalse((self.path / 'check-count.json').exists())
        self.assertFalse((self.path / 'checks.json').exists())  # never enable a legacy Stop hook

    def test_imported_rules_remain_intact_and_one_bad_pattern_does_not_block_later_rules(self):
        config = self.path / 'checks.json'
        data = json.dumps({'rules': [{'id': 'invalid', 'break': '('},
                                     {'id': 'slow', 'break': '(a+)+$'},
                                     {'id': 'answer', 'break': 'answer', 'reason': '{id} matched {hit}.'}]})
        config.write_text(data)
        config.chmod(0o600)
        self.assertEqual({'id': 'answer', 'reason': "answer matched 'Answer'."},
                         self.evaluate(['invalid', 'slow', 'answer'], 'a' * 100 + '! Answer.'))
        listed = checks.list_rules(self.args)
        self.assertNotIn('invalid', [r['id'] for r in listed['rules']])
        self.assertEqual('answer', self.evaluate(['answer'], '\n' * 10000 + 'Answer.')['id'])
        checks.set_rule(dict(self.args, id='answer', enabled=False, baseHash=listed['baseHash']))
        self.assertIsNone(self.evaluate(['answer'], 'Answer.'))
        self.assertEqual(data, config.read_text())
        config.write_text('invalid JSON')
        self.assertIsNone(self.evaluate([]))


class ShippedHooks(unittest.TestCase):
    """brush-rules fires on the behaviour, stays silent otherwise, and is off when switched off. Hooks that Essence
    no longer ships fire nothing and break nothing."""

    # What an older host sends for each hook that is gone.
    REMOVED = {'restart-claim': {'restarted': False},
               'spawn-guard': {'held': [{'key': 'brief.md', 'agent': 'Builder'}]},
               'unfinished-work': {'ended': [{'id': 'Builder', 'status': 'failed'}]},
               'repo-delete': {'command': 'gh repo delete someone/project --yes'}}

    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / 'store'
        self.args = {'path': str(self.path)}
        store.create(dict(self.args, scope='personal'))

    def reply(self, text, *ids, **facts):
        return checks.evaluate(dict(self.args, enabledIds=list(ids), reply=text, userText='Go on.', facts=facts))['fired']

    def action(self, key, **facts):
        return checks.evaluate_action(dict(self.args, id=key, facts=facts))['fired']

    def switch(self, key, enabled):
        listed = checks.list_rules(self.args)
        checks.set_rule(dict(self.args, id=key, enabled=enabled, baseHash=listed['baseHash']))

    def write(self, rel, text):
        target = self.path / rel
        target.parent.mkdir(exist_ok=True)
        target.write_text(text)

    def shipped(self):
        return [(r['id'], r['kind'], r['enabled']) for r in checks.list_rules(self.args)['rules'] if r.get('shipped')]

    def test_only_brush_rules_is_listed_and_on_by_default(self):
        self.assertEqual([('brush-rules', 'action', True)], self.shipped())

    def test_an_older_host_may_still_ask_for_a_removed_hook(self):
        for key, facts in self.REMOVED.items():
            with self.subTest(hook=key):
                self.assertIsNone(self.action(key, **facts))
                self.assertIsNone(self.reply("I'm back. Next step.", key, 'brush-rules', **facts))
        self.switch('sign-off', True)  # the facts do not get in the way of the person's rules
        facts = {**self.REMOVED['restart-claim'], **self.REMOVED['unfinished-work']}
        self.assertEqual('sign-off', self.reply("I'm back. Good night!", 'sign-off', **facts)['id'])

    def test_a_saved_switch_for_a_removed_hook_is_harmless(self):
        for value in (True, False):
            with self.subTest(value=value):
                self.write('.essence-check-switches.json', json.dumps(dict.fromkeys(self.REMOVED, value)))
                self.assertEqual([('brush-rules', 'action', True)], self.shipped())
                self.assertIsNone(self.reply('Next step.', 'sign-off'))
                self.assertIn('No Triggers: line', self.tea('Triggers: tea, kettle\n', ''))
                self.switch('brush-rules', False)
                self.assertEqual([('brush-rules', 'action', False)], self.shipped())

    def test_a_rule_of_the_persons_own_may_use_any_hook_id(self):
        self.write('checks.json', json.dumps({'rules': [{'id': 'brush-rules', 'break': 'never-said'},
                                                        {'id': 'repo-delete', 'break': 'banana'}]}))
        self.assertIsNone(self.tea('Triggers: tea, kettle\n', ''))  # it replaces the shipped hook
        self.assertEqual('repo-delete', self.reply('A banana.', 'brush-rules', 'repo-delete')['id'])

    def brushes(self):
        rules = {'rules': [{'name': 'kettle', 'platform': 'Kettlecloud', 'words_any_case': ['kettlecloud'],
                            'brushes': ['kettle-login'], 'marker': 'Read the current Kettlecloud docs'}]}
        self.write('brush-rules.json', json.dumps(rules))
        self.write('brushes/kettle-login.md', '# Brush: kettle-login\n\nRead the current Kettlecloud docs first.\n')

    TEA = ('# Tea\n\nLast updated: 2026-01-02\nTriggers: tea, kettle\n\n- STATE 2026-01-02 We use Kettlecloud.\n'
           '- Brushes: none\n')

    def tea(self, old='', new='', **facts):
        """The reason after an edit left the clean page with `old` replaced by `new`, or None."""
        self.write('landscapes/tea.md', self.TEA.replace(old, new, 1) if old else self.TEA + new)
        fired = self.action('brush-rules', document='landscape:tea', **facts)
        return fired and fired['reason']

    def test_brush_rules_fire_after_an_edit_that_breaks_the_persons_rules(self):
        self.brushes()
        self.assertIn('landscape:tea: Mentions Kettlecloud', self.tea())
        self.write('brushes/kettle-login.md', '# Brush: kettle-login\n')
        self.assertIn('lost its rule', self.tea('Brushes: none', 'Brushes: kettle-login'))
        self.assertIn('lost its rule', self.action('brush-rules', document='brush:kettle-login')['reason'])

    def test_brush_rules_silent_without_a_rules_file_a_problem_or_the_switch(self):
        self.assertIsNone(self.tea())  # no file means no rules
        self.brushes()
        self.assertIsNone(self.action('brush-rules', document='portrait'))
        self.assertIsNone(self.tea('Brushes: none', 'Brushes: kettle-login'))
        self.switch('brush-rules', False)
        self.assertIsNone(self.tea('Triggers: tea, kettle\n', ''))

    def test_brush_rules_report_each_problem_of_an_edited_landscape(self):
        cases = (('Triggers: tea, kettle\n', '', 'No Triggers: line'),
                 ('- Brushes: none\n', '', 'No Brushes line'),
                 ('- Brushes: none\n', '## Brushes\n', 'No Brushes line'),
                 ('Last updated: 2026-01-02\n', '', 'No Last updated: YYYY-MM-DD line'),
                 ('Last updated: 2026-01-02', 'Last updated: 2026-01-01', '2026-01-01 is older than line 6 (2026-01-02)'),
                 ('', '- STATE 2026-01-01 No kettle.\n', '2 STATE lines; keep only the current one (line 8)'))
        for old, new, message in cases:
            with self.subTest(message=message):
                reason = self.tea(old, new)
                self.assertIn('landscape:tea: ', reason)
                self.assertIn(message, reason)
                self.assertNotIn('brush-rules.json', reason)
                self.assertIn('Fix them with a small exact edit.', reason)
        self.brushes()  # with a rules file they are reported beside its rules
        reason = self.tea('Triggers: tea, kettle\n', '')
        self.assertIn('No Triggers: line', reason)
        self.assertIn('Mentions Kettlecloud', reason)

    def test_brush_rules_report_every_problem_of_one_page_at_once(self):
        long = '- ' + 'y' * 700
        self.write('landscapes/tea.md', f'# Tea\n\nLast updated: 2026-01-01\n- STATE 2026-01-02 a\n- STATE b\n{long}\n')
        reason = self.action('brush-rules', document='landscape:tea', written=long)['reason']
        for part in ('No Triggers', 'No Brushes', 'is older than', '2 STATE lines', '702 characters', 'small exact edit.'):
            self.assertIn(part, reason)

    def test_brush_rules_ignore_future_dates(self):
        self.assertIsNone(self.tea('', '- The lease ends 2999-01-01.\n'))

    def test_brush_rules_report_only_the_long_lines_the_edit_wrote(self):
        old, new = '- ' + 'o' * 700, '- ' + 'n' * 650
        both = f'{old}\n{new}\n'
        self.assertIsNone(self.tea('', both))  # a host that does not send what was written
        self.assertIsNone(self.tea('', both, written='- Brushes: none'))
        reason = self.tea('', both, written=f'- Brushes: none\n{new}\n')
        self.assertIn('652 characters; the limit is 600. Split it, one fact per line (line 9)', reason)
        self.assertNotIn('702 characters', reason)
        for unusable in (None, 7, [new]):
            self.assertIsNone(self.tea('', both, written=unusable))

    def test_brush_rules_blame_only_the_edited_landscape(self):
        self.write('landscapes/old.md', '# Old\n')
        self.assertIsNone(self.tea())
        self.write('landscapes/INDEX.md', '# Index\n')  # a list of the pages, not a page
        self.assertIsNone(self.action('brush-rules', document='landscape:INDEX'))
        self.brushes()
        self.assertIsNone(self.tea('Brushes: none', 'Brushes: kettle-login'))
        self.assertIsNone(self.action('brush-rules', document='brush:kettle-login'))
