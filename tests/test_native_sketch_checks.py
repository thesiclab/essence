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
import essence_hooks as hooks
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
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / 'store'
        self.args = {'path': str(self.path)}
        store.create(dict(self.args, scope='personal'))

    def reply(self, text, **facts):
        ids = list(hooks.SHIPPED)
        return checks.evaluate(dict(self.args, enabledIds=ids, reply=text, userText='Go on.', facts=facts))['fired']

    def action(self, key, **facts):
        return checks.evaluate_action(dict(self.args, id=key, facts=facts))['fired']

    def switch(self, key, enabled):
        listed = checks.list_rules(self.args)
        checks.set_rule(dict(self.args, id=key, enabled=enabled, baseHash=listed['baseHash']))

    def test_listed_on_by_default_beside_the_examples(self):
        listed = {r['id']: r for r in checks.list_rules(self.args)['rules']}
        for key in hooks.SHIPPED:
            self.assertTrue(listed[key]['enabled'])
            self.assertTrue(listed[key]['shipped'])
        self.assertFalse(listed['sign-off']['enabled'])

    def test_restart_claim_fires_only_when_no_restart_happened(self):
        fired = self.reply("I'm back. The tests pass.", restarted=False)
        self.assertEqual('restart-claim', fired['id'])
        self.assertIn("I'm back", fired['reason'])
        self.assertIsNone(self.reply("I'm back. The tests pass.", restarted=True))
        self.assertIsNone(self.reply("I'm back. The tests pass."))  # host gave no process fact
        self.assertIsNone(self.reply('The tests pass.', restarted=False))
        self.assertIsNone(self.reply('The log says `after the restart`.', restarted=False))
        self.assertIsNone(self.reply('The pod is back after a restart of the node.', restarted=False))

    def test_restart_claim_switched_off_does_not_fire(self):
        self.switch('restart-claim', False)
        self.assertIsNone(self.reply("I'm back.", restarted=False))

    def test_spawn_guard_fires_on_a_held_brief_or_a_doubled_one(self):
        held = [{'key': 'tasks/brief.md', 'agent': 'Builder'}]
        fired = self.action('spawn-guard', held=held)
        self.assertEqual('spawn-guard', fired['id'])
        self.assertIn('tasks/brief.md (agent Builder is still running)', fired['reason'])
        self.assertIn('two new agents', self.action('spawn-guard', twice='tasks/brief.md')['reason'])
        self.assertIsNone(self.action('spawn-guard', held=[]))

    def test_spawn_guard_switched_off_does_not_fire(self):
        self.switch('spawn-guard', False)
        self.assertIsNone(self.action('spawn-guard', held=[{'key': 'brief.md', 'agent': 'Builder'}]))

    def test_a_rule_of_the_persons_own_with_the_same_id_replaces_the_shipped_hook(self):
        config = self.path / 'checks.json'
        config.write_text(json.dumps({'rules': [{'id': 'restart-claim', 'break': 'never-said'}]}))
        config.chmod(0o600)
        self.assertIsNone(self.reply("I'm back.", restarted=False))
        self.assertIsNone(self.action('spawn-guard'))

    def test_reply_hooks_and_action_hooks_stay_apart(self):
        with self.assertRaises(store.StoreError):
            checks.evaluate_action(dict(self.args, id='restart-claim', facts={}))
        self.assertIsNone(self.reply('Starting it.', held=[{'key': 'brief.md', 'agent': 'Builder'}]))


class MoreShippedHooks(unittest.TestCase):
    """unfinished-work, brush-rules and repo-delete: each fires on the behaviour, stays silent otherwise, and is off
    when switched off."""

    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / 'store'
        self.args = {'path': str(self.path)}
        store.create(dict(self.args, scope='personal'))

    def reply(self, text, ended):
        args = dict(self.args, enabledIds=['unfinished-work'], reply=text, userText='Go on.', facts={'ended': ended})
        return checks.evaluate(args)['fired']

    def action(self, key, **facts):
        return checks.evaluate_action(dict(self.args, id=key, facts=facts))['fired']

    def switch(self, key, enabled):
        listed = checks.list_rules(self.args)
        checks.set_rule(dict(self.args, id=key, enabled=enabled, baseHash=listed['baseHash']))

    def write(self, rel, text):
        target = self.path / rel
        target.parent.mkdir(exist_ok=True)
        target.write_text(text)

    def test_listed_as_shipped_hooks_on_by_default(self):
        listed = {r['id']: r for r in checks.list_rules(self.args)['rules']}
        self.assertEqual('reply', listed['unfinished-work']['kind'])
        self.assertEqual('action', listed['brush-rules']['kind'])
        self.assertEqual('action', listed['repo-delete']['kind'])
        self.assertTrue(all(listed[k]['enabled'] for k in ('unfinished-work', 'brush-rules', 'repo-delete')))

    def ended(self, text, **work):
        return self.reply(text, [{'id': k.replace('_', '-'), 'status': v} for k, v in work.items()])

    def test_unfinished_work_accepts_named_work_in_ordinary_words(self):
        for text, work in (
                ('Scout found three callers.', {'Scout': 'completed'}),
                ("The scout's report says three callers use it.", {'Scout': 'completed'}),
                ("Scout is back with the list; it's ready.", {'Scout': 'completed'}),
                ('Builder crashed, so the parser still needs work.', {'Builder': 'failed'}),
                ('I stopped Builder because you asked me to drop it.', {'Builder': 'cancelled'}),
                ('Builder failed halfway; I will restart it after lunch.', {'Builder': 'failed'}),
                ('The builder ran out of time before it reached the tests.', {'Builder': 'failed'}),
                ('Builder finished the parser but died before the tests.', {'Builder': 'failed'}),
                ('Builder was cancelled, as you wanted.', {'Builder': 'cancelled'}),
                ('We no longer need Builder, so I ended it.', {'Builder': 'cancelled'}),
                ('`npm-build` exited with code 1: a missing import.', {'npm_build': 'failed'}),
                ('Scout counted three callers, all in the client.', {'Scout': 'completed'}),
                ('According to Scout, nothing else uses this function.', {'Scout': 'completed'}),
                ('Scout and Reader agree: the setting is unused.', {'Scout': 'completed', 'Reader': 'completed'}),
                ('Both agents are back: three callers.', {'Scout': 'completed', 'Reader': 'completed'}),
                ('Scout has the list. Builder hit an error on line 40, so the parser is untouched.',
                 {'Scout': 'completed', 'Builder': 'failed'})):
            with self.subTest(text=text):
                self.assertIsNone(self.ended(text, **work))

    def test_unfinished_work_fires_when_ended_work_is_left_out(self):
        for text, work, hit in (
                ('The parser work goes on tomorrow.', {'Builder': 'failed'}, 'Builder (failed) not named'),
                ('All agents are done.', {'Builder': 'failed'}, 'Builder (failed) not named'),
                ('Here is the plan for the docs.', {'Builder': 'cancelled'}, 'Builder (cancelled) not named'),
                ('Scout found three callers.', {'Scout': 'completed', 'Builder': 'failed'},
                 ': Builder (failed) not named'),
                ('The rebuilder is fine.', {'Builder': 'failed'}, 'Builder (failed) not named'),
                ('Builder-2 is running.', {'Builder': 'failed'}, 'Builder (failed) not named'),
                ('Next I will open the PR.', {'npm_build': 'failed'}, 'npm-build (failed) not named')):
            with self.subTest(text=text):
                fired = self.ended(text, **work)
                self.assertEqual('unfinished-work', fired['id'])
                self.assertIn(hit, fired['reason'])

    def test_unfinished_work_stays_silent_with_nothing_ended_or_switched_off(self):
        self.assertIsNone(self.reply('Here is the plan.', []))
        self.assertIsNone(self.reply('Here is the plan.', [{'id': 'Builder', 'status': 'running'}]))
        self.switch('unfinished-work', False)
        self.assertIsNone(self.reply('Here is the plan.', [{'id': 'Builder', 'status': 'failed'}]))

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

    def test_repo_delete_blocks_every_owner_until_the_person_allows_one(self):
        for command in ('gh repo delete someone/project --yes', 'gh repo delete --yes',
                        'gh api -X DELETE repos/someone/project', 'cd x && sudo gh repo delete $OWNER/project',
                        'curl -X DELETE https://api.github.com/repos/someone/project', 'bash -c "gh repo delete a/b"'):
            with self.subTest(command=command):
                fired = self.action('repo-delete', command=command)
                self.assertEqual('repo-delete', fired['id'])
                self.assertIn('repo-delete.json', fired['reason'])
                self.assertIn(str(self.path), fired['reason'])
        self.write('repo-delete.json', json.dumps({'allowed_owners': ['Someone']}))
        self.assertIsNone(self.action('repo-delete', command='gh repo delete someone/project --yes'))
        self.assertIn("owner 'other'", self.action('repo-delete', command='gh repo delete other/x')['reason'])

    def test_repo_delete_silent_on_other_commands_and_when_switched_off(self):
        for command in ('gh repo view someone/project', 'gh api -X DELETE repos/someone/project/git/refs/heads/x',
                        'echo "gh repo delete someone/project"', "grep 'gh repo delete' notes.txt",
                        'git commit -m "gh repo delete a/b"', 'rm -rf build && git branch --delete old'):
            with self.subTest(command=command):
                self.assertIsNone(self.action('repo-delete', command=command))
        self.switch('repo-delete', False)
        self.assertIsNone(self.action('repo-delete', command='gh repo delete someone/project --yes'))
