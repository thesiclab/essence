"""The recall-score command on a small invented store."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_native_proposals as protocol

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'recall-score'
PAGE = '# {0}\n\nLast updated: 2026-01-02\nTriggers: {1}\n\n## Now\n\n- {2}\n'


class RecallScore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.tests = Path(tmp.name).resolve() / 'store', Path(tmp.name) / 'tests.jsonl'
        self.assertTrue(protocol.call('store.create', dict(path=str(self.root), scope='personal'))['ok'])
        self.page('kitchen', 'oven, breaker', 'The breaker for the ovens is behind the pantry door.')
        self.page('garden', 'tomato, seeds', 'The seeds are in the shed.')
        self.page('money', 'budget, invoice', 'Invoices go out on Friday.')

    def page(self, slug, triggers, line):
        path = self.root / 'landscapes' / f'{slug}.md'
        path.write_text(PAGE.format(slug, triggers, line))
        path.chmod(0o600)

    def run_on(self, *tests, **env):
        self.tests.write_bytes(b''.join((t if isinstance(t, bytes) else (t if isinstance(t, str) else json.dumps(t)).encode())
                                        + b'\n' for t in tests))
        return subprocess.run([sys.executable, SCRIPT, self.root, self.tests], capture_output=True, text=True, timeout=20,
                              env={**os.environ, **env})

    def test_each_outcome_is_counted_and_only_what_did_not_pass_is_listed(self):
        run = self.run_on(
            {'message': 'The oven is cold', 'pages': ['garden', 'kitchen']},
            {'message': 'Thanks!', 'pages': []},
            {'message': 'The tomato bed is dry', 'pages': []},
            {'message': 'Who waters the plants?', 'pages': ['garden']},
            {'message': 'Where is the ladder?', 'pages': ['attic']},
            '',
            {'search': 'pantry', 'finds': 'The breaker for the ovens'},
            {'search': 'fuse', 'finds': 'The breaker for the ovens'},
            {'search': 'seeds', 'finds': 'The breaker for the ovens'},
            {'search': 'pantry', 'finds': 'A line nobody wrote'})
        self.assertEqual((run.returncode, run.stderr), (0, ''))
        self.assertEqual(run.stdout.splitlines(), [
            '3 of 7 passed; 3 missed, 1 wrong page, 2 gone',
            '  line 3  wrong  The tomato bed is dry  -> landscape:garden',
            '  line 4  missed  Who waters the plants?',
            '  line 5  gone  Where is the ladder?',
            '  line 8  missed  search: fuse',
            '  line 9  missed  search: seeds',
            '  line 10  gone  search: pantry'])

    def test_a_later_page_of_results_is_a_miss(self):
        self.page('attic', 'ladder', '\n- '.join(['A box of seeds.'] * 12))
        run = self.run_on({'search': 'seeds', 'finds': 'The seeds are in the shed'})
        self.assertIn('0 of 1 passed; 1 missed', run.stdout)

    def test_any_line_with_the_text_is_enough(self):
        self.page('attic', 'ladder', '\n- '.join(['A box of seeds.'] * 20))
        self.assertIn('1 of 1 passed', self.run_on({'search': 'seeds', 'finds': 'seeds'}).stdout)

    def test_what_the_finder_takes_is_scored(self):
        run = self.run_on({'message': '', 'pages': []}, {'message': 'x' * 64_000, 'pages': []},
                          {'search': ' pantry\r\n', 'finds': 'The breaker'}, {'search': 'x' * 160, 'finds': 'The breaker'})
        self.assertEqual((run.returncode, run.stderr), (0, ''))
        self.assertIn('3 of 4 passed; 1 missed', run.stdout)

    def test_a_letter_the_terminal_cannot_show_does_not_end_the_run(self):
        for output, shown in (('ascii', 'T\\xfcr'), ('ascii:surrogateescape', 'T\\xfcr'), ('ascii:replace', 'T?r')):
            run = self.run_on({'message': 'Wo ist die Tür?', 'pages': ['garden']}, {'search': 'fuse', 'finds': 'The breaker'},
                              PYTHONIOENCODING=output)
            self.assertEqual((run.returncode, run.stderr, len(run.stdout.splitlines())), (0, '', 3), output)
            self.assertIn(shown, run.stdout)

    def test_a_list_with_other_line_ends_and_blank_lines_is_scored(self):
        test = b'{"message": "Thanks!", "pages": []}'
        self.assertIn('4 of 4 passed', self.run_on(test + b'\r' + test + b'\r\n' + test, '\u00a0', test).stdout)

    def test_a_closed_output_does_not_end_in_a_traceback(self):
        self.run_on({'message': 'Thanks!', 'pages': []})
        run = subprocess.run(['sh', '-c', 'exec "$@" >&-', 'sh', sys.executable, SCRIPT, self.root, self.tests],
                             stderr=subprocess.PIPE, text=True, timeout=20)
        self.assertEqual((run.returncode, run.stderr), (0, ''))

    def test_one_remaining_page_is_enough_and_the_text_is_taken_literally(self):
        run = self.run_on({'message': 'The oven is cold', 'pages': ['attic', 'kitchen']},
                          {'search': 'pantry', 'finds': 'The breaker .* door'})
        self.assertEqual(run.stdout.splitlines(), ['1 of 1 passed; 0 missed, 0 wrong page, 1 gone',
                                                   '  line 2  gone  search: pantry'])

    def test_a_page_too_weak_to_be_shown_does_not_count_as_picked(self):
        for slug, line in (('roof', 'The hose is rolled up.'), ('yard', 'Swept.'), ('cellar', 'Dry.'), ('porch', 'Painted.')):
            self.page(slug, 'hose', line)
        self.assertIn('1 of 1 passed', self.run_on({'message': 'The hose is cold', 'pages': []}).stdout)

    def test_a_run_leaves_the_store_as_it_was(self):
        def state():
            return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in self.root.rglob('*')}
        before = state()
        self.run_on({'message': 'The oven is cold', 'pages': []}, {'search': 'pantry', 'finds': 'The breaker'})
        self.assertEqual(state(), before)

    def test_a_missing_store_or_list_is_refused_in_one_line(self):
        self.tests.write_text('{"message": "Thanks!", "pages": []}\n')
        for store, tests in ((self.root / 'nowhere', self.tests), (self.root / 'landscapes', self.tests),
                             (self.root, self.root / 'nowhere')):
            run = subprocess.run([sys.executable, SCRIPT, store, tests], capture_output=True, text=True, timeout=20)
            self.assertEqual((run.returncode, run.stdout, len(run.stderr.splitlines())), (2, '', 1), run.stderr)

    def test_a_line_that_cannot_be_scored_is_named_and_nothing_is_scored(self):
        search = lambda text: {'search': text, 'finds': 'x'}
        for bad in ('{"message": "Hi"}', 'not json', '{"message": "Hi", "pages": "kitchen"}', '{"search": "", "finds": "x"}',
                    '[' * 200_000, '{"message": "hi \\ud83d", "pages": []}', {'message': 'a\0b', 'pages': []},
                    {'message': 'x' * 64_001, 'pages': []}, search('x' * 161), search('é' * 81), search('one\ntwo'),
                    search('one\rtwo'), {'search': 'pantry', 'finds': 'The breaker\n'}, {'search': 'pantry', 'finds': 'The\rbreaker'},
                    {'search': 'pantry', 'finds': 'the pantry door.\n'}, b'{"message": "\xff", "pages": []}',
                    b'{"search": "pantry", "finds": "\xff"}'):
            run = self.run_on({'message': 'Thanks!', 'pages': []}, bad)
            self.assertEqual((run.returncode, run.stdout), (2, ''), str(bad)[:60])
            self.assertIn('line 2', run.stderr)


if __name__ == '__main__':
    unittest.main()
