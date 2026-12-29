"""scrapbook.add, scrapbook.list and scrapbook.remove (scrapbook: 1) against disposable stores."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time
import unittest

import test_native_proposals as protocol


class Scrapbook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'store'
        self.ok('store.create', scope='personal')

    def call(self, op, **args):
        return protocol.call(op, dict(path=str(self.root), **args))

    def ok(self, op, **args):
        reply = self.call(op, **args)
        self.assertTrue(reply['ok'], reply)
        return reply['result']

    def test_add_list_and_remove_for_good(self):
        self.assertEqual(self.ok('scrapbook.list'), {'items': [], 'nextCursor': None})
        long = '\U0001f350' * 16384  # The largest note on the wire; six do not fit one reply.
        texts = ['The quince pump\nneeds priming.', 'Keep the ladder.', *[long] * 6]
        ids = [self.ok('scrapbook.add', sessionId='ab'[i % 2], text=text)['id'] for i, text in enumerate(texts)]
        self.assertEqual((self.root / 'scrapbook.jsonl').stat().st_mode & 0o777, 0o600)
        items, cursor = [], 0
        while cursor is not None:
            page = self.ok('scrapbook.list', cursor=cursor)
            items, cursor = items + page['items'], page['nextCursor']
        self.assertEqual([(i['id'], i['text']) for i in items], list(zip(ids, texts)))
        self.assertRegex(items[0]['time'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertEqual([i['id'] for i in self.ok('scrapbook.list', sessionId='a')['items']], ids[::2])
        self.assertEqual(self.ok('browse.search', query='quince')['items'], [])
        self.assertEqual([i['id'] for i in self.ok('browse.list')['items']], ['portrait'])

        gone = [ids[0], *ids[2:]]
        (self.root / '.scrapbook-new').write_text('quince')  # What an interrupted change leaves.
        self.assertEqual(self.ok('scrapbook.remove', ids=gone), {'removed': 7})
        self.assertEqual(self.ok('scrapbook.remove', ids=gone), {'removed': 0})
        self.assertEqual(self.ok('scrapbook.list'), {'items': [items[1]], 'nextCursor': None})
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'quince', path.read_bytes(), path)
        self.assertEqual(self.call('scrapbook.remove', ids=['../portrait.md'])['error']['code'], 'invalid_request')

    def test_two_writers_at_once_lose_no_note(self):
        def write(name):
            for number in range(10):
                for _ in range(200):  # A busy store asks the caller to try again.
                    reply = self.call('scrapbook.add', sessionId=name, text=f'{name} {number}')
                    if reply['ok']:
                        break
                    self.assertIn('Store is busy', reply['error']['message'])
                    time.sleep(0.01)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(write, 'ab'))
        for name in 'ab':
            texts = [i['text'] for i in self.ok('scrapbook.list', sessionId=name)['items']]
            self.assertEqual(texts, [f'{name} {number}' for number in range(10)])


if __name__ == '__main__':
    unittest.main()
