"""The recall-score command on a small invented store."""
import json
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

    def run_on(self, *tests):
        self.tests.write_text(''.join((t if isinstance(t, str) else json.dumps(t)) + '\n' for t in tests))
        return subprocess.run([sys.executable, SCRIPT, self.root, self.tests], capture_output=True, text=True, timeout=20)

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

    def test_a_line_that_is_not_a_test_is_named_and_nothing_is_scored(self):
        for bad in ('{"message": "Hi"}', 'not json', '{"message": "Hi", "pages": "kitchen"}', '{"search": "", "finds": "x"}'):
            run = self.run_on({'message': 'Thanks!', 'pages': []}, bad)
            self.assertEqual((run.returncode, run.stdout), (2, ''), bad)
            self.assertIn('line 2', run.stderr)


if __name__ == '__main__':
    unittest.main()
