"""Landscape metadata must come from visible lines with values."""
import datetime
import importlib.util
from pathlib import Path
import tempfile
import unittest

import test_native_proposals as protocol


class LandscapeMetadata(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'store'
        protocol.call('store.create', dict(path=str(self.root), scope='personal'))
        (self.root / 'landscapes').mkdir(mode=0o700, exist_ok=True)

    def check(self, text):
        page = self.root / 'landscapes' / 'tea.md'
        page.write_text(text)
        page.chmod(0o600)
        reply = protocol.call('landscape.check', dict(path=str(self.root), documentId='landscape:tea'))
        self.assertTrue(reply['ok'], reply)
        return reply['result']['problems']

    def test_comments_fences_and_empty_values_do_not_supply_metadata(self):
        text = ('<!--\nTriggers: tea\n- Brushes: none\nLast updated: 2000-01-01\n-->\n'
                '# Tea\nLast updated: 2000-01-01\nTriggers:   <!-- example -->\n- Brushes:  \n'
                '```markdown\nTriggers: tea\n- Brushes: none\n2099-01-01\n```\n'
                '~~~\n2026-01-02\n~~~\n')
        rules = {p['rule'] for p in self.check(text)}
        self.assertEqual(rules, {'triggers'})

    def test_only_visible_dates_make_last_updated_stale(self):
        text = ('# Tea\nLast updated: 2000-01-01\nTriggers: tea\n- Brushes: none\n'
                '<!-- 2001-01-01 -->\n```\n2002-01-01\n```\n')
        self.assertEqual(self.check(text), [])
        problems = self.check(text + '- Changed 2003-01-01.\n')
        self.assertEqual([(p['rule'], p.get('line')) for p in problems], [('last-updated', 2)])

    def test_hidden_or_empty_brushes_are_not_listed(self):
        path = Path(__file__).resolve().parents[1] / 'hooks' / 'essence-brush-rules.py'
        spec = importlib.util.spec_from_file_location('brush_rules', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        text = ('<!--\n- Brushes: kettle\n-->\n```\n- Brushes: kettle\n```\n'
                '- Brushes:  <!-- kettle -->\n**Brushes:**  \n')
        self.assertEqual(module.brushes_lines(text), [])
        self.assertEqual(module.brushes_lines(text + '- Brushes: none\n'), [' none'])

    def test_hidden_stamp_does_not_override_real_stamp(self):
        today = datetime.date.today().isoformat()
        text = ('<!--\nLast updated: 1999-01-01\n-->\n# Tea\n'
                f'Last updated: {today}\nTriggers: tea\n- Brushes: none\n')
        self.assertEqual(self.check(text), [])
