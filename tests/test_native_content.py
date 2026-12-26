import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_native_proposals as protocol

ROOT = Path(__file__).resolve().parents[1]


class NativeContent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.store = self.home / 'store'
        self.ok('store.create', scope='work')

    def request(self, op, **args):
        args['path'] = str(self.store)
        p = subprocess.run([sys.executable, '-I', ROOT / 'scripts/essence-protocol.py'],
                           cwd=self.home, env={'HOME': str(self.home)}, text=True, capture_output=True,
                           input=json.dumps({'v': 1, 'id': 'content', 'op': op, 'args': args}), timeout=5)
        self.assertEqual((p.returncode, p.stderr), (0, ''))
        return json.loads(p.stdout)

    def ok(self, op, **args):
        r = self.request(op, **args)
        self.assertTrue(r['ok'], r)
        return r['result']

    def landscape(self, slug, trigger):
        return self.ok('browse.create', kind='landscape', slug=slug, title=slug.title(), triggers=[trigger])

    def test_host_receipt_is_scoped_and_deduplicated_without_text(self):
        source = dict(profileId='profile-a', sessionId='session-a', branchId='branch-a',
                      firstId='31', lastId='32', start=31, end=32)
        for _ in range(2):
            self.ok('learning.recordHostReceipt', source=source, outcome='saved')
        self.assertEqual(self.ok('learning.hostReceipts', profileId='profile-a')['items'],
                         [{'source': source, 'outcome': 'saved'}])
        self.assertEqual(self.ok('learning.hostReceipts', profileId='profile-b')['items'], [])
        error = self.request('learning.recordHostReceipt', source=source, outcome='saved', text='Conversation')
        self.assertEqual(error['error']['code'], 'invalid_request')

    def test_search_keeps_disagreeing_exact_quotes_and_source_pointers(self):
        orchard = self.landscape('orchard', 'fruit')
        landscape = self.ok('browse.read', id=orchard['id'])
        self.ok('browse.edit', id=orchard['id'], baseHash=landscape['baseHash'],
                text=landscape['text'] + '\n## Handoff\n\nPEAR-17 is ready.\nPEAR-170 is ready.\n')
        portrait = self.ok('browse.read', id='portrait')
        self.ok('browse.edit', id='portrait', baseHash=portrait['baseHash'],
                text=portrait['text'].replace('### 2. COMMUNICATION', '### 2. COMMUNICATION\n\nPEAR-17 is not ready.'))
        month = self.ok('sketch.append', text='PEAR-17 is waiting on the label.')['id']
        result = self.ok('browse.search', query='pear-17')
        self.assertEqual(result['status'], 'matches')
        self.assertIsNone(result['nextCursor'])
        first, second, third = result['items']
        self.assertEqual((first['file'], first['section'], first['quote']),
                         ('portrait.md', '2. COMMUNICATION', 'PEAR-17 is not ready.'))
        self.assertEqual((second['file'], second['section'], second['quote']),
                         ('landscapes/orchard.md', 'Handoff', 'PEAR-17 is ready.'))
        self.assertEqual(third['id'], month)
        self.assertIn('PEAR-17 is waiting on the label.', third['quote'])
        for hit in result['items']:
            lines = self.ok('browse.read', id=hit['id'])['text'].splitlines()
            self.assertEqual(lines[hit['line'] - 1], hit['quote'])
            self.assertLess(hit['sectionLine'], hit['line'])
        self.assertEqual(self.ok('browse.search', query='pear-1'),
                         {'items': [], 'nextCursor': None, 'status': 'no_match'})

    def test_a_search_hit_opens_its_section_then_the_whole_file(self):
        sys.path.insert(0, str(ROOT / 'scripts'))
        import essence_content
        self.assertEqual(essence_content.CAPABILITIES['sectionRead'], 1)
        orchard = self.landscape('orchard', 'fruit')
        landscape = self.ok('browse.read', id=orchard['id'])
        self.ok('browse.edit', id=orchard['id'], baseHash=landscape['baseHash'],
                text=landscape['text'] + '\n## Handoff\n\nPEAR-17 is ready.\n\n### Detail\n\nBoxed.\n\n'
                '```\n## Handoff\n```\n\n## Later\n\nUnrelated.\n\n## Handoff\n\nSecond handoff note.\n')
        hit = self.ok('browse.search', query='pear-17')['items'][0]
        read = self.ok('browse.read', id=hit['id'], section=hit['section'])
        self.assertEqual(read['section'], 'Handoff')
        first, second = read['sections']
        # A section runs to the next heading of its level; deeper headings and fenced lines stay inside it.
        self.assertEqual(first['text'], '## Handoff\n\nPEAR-17 is ready.\n\n### Detail\n\nBoxed.\n\n```\n## Handoff\n```\n\n')
        self.assertEqual(first['line'], hit['sectionLine'])
        self.assertEqual(second['text'], '## Handoff\n\nSecond handoff note.\n')
        self.assertFalse(first['truncated'])
        whole = self.ok('browse.read', id=hit['id'], cursor=first['cursor'])
        self.assertTrue(whole['text'].startswith(first['text']))
        self.assertIn('Unrelated.', whole['text'])
        portrait = self.ok('browse.read', id='portrait', section='2. COMMUNICATION')['sections']
        self.assertEqual(len(portrait), 1)
        self.assertTrue(portrait[0]['text'].startswith('### 2. COMMUNICATION'))
        self.assertEqual(self.ok('browse.read', id='portrait', section='No such heading')['sections'], [])
        self.assertEqual(self.request('browse.read', id='portrait', section='a\nb')['error']['code'], 'invalid_request')

    def test_search_pages_without_hiding_later_notes(self):
        orchard = self.landscape('orchard', 'fruit')
        landscape = self.ok('browse.read', id=orchard['id'])
        self.ok('browse.edit', id=orchard['id'], baseHash=landscape['baseHash'],
                text=landscape['text'] + ''.join(f'\n- ticket-17 record {i}' for i in range(15)) + '\n')
        first = self.ok('browse.search', query='ticket-17')
        second = self.ok('browse.search', query='ticket-17', cursor=first['nextCursor'])
        self.assertEqual([hit['quote'] for hit in first['items'] + second['items']],
                         [f'- ticket-17 record {i}' for i in range(15)])
        self.assertIsNone(second['nextCursor'])

    def test_only_relevant_landscapes_reach_context_and_triggers_can_change(self):
        one = self.landscape('orchard', 'apple')
        self.landscape('plumbing', 'pipe')
        def select(query):
            return self.ok('context.select', event='input', query=query)['items']
        self.assertEqual([x['id'] for x in select('An APPLE')], [one['id']])
        self.ok('browse.triggers', id=one['id'], baseHash=one['baseHash'], triggers=['pear'])
        self.assertEqual(select('An apple'), [])
        self.assertIn('Triggers: pear', select('A pear')[0]['text'])
        r = self.ok('context.select', event='compact', budgetBytes=32, actionLandscape=one['id'])
        self.assertEqual([x['id'] for x in r['items']], ['portrait', one['id']])
        self.assertTrue(all(x['omitted'] for x in r['items']))
        identity = self.ok('context.select', event='start')['items'][0]
        self.assertIn('### 1.', identity['text'])
        self.assertNotIn('### 2.', identity['text'])
        self.assertTrue(identity['omitted'])
        self.assertLessEqual(sum(len(x['text'].encode()) for x in r['items']), 32)

    def listed(self, room=4096):
        return self.ok('context.select', event='start', listBytes=room)['landscapeList']

    def test_a_new_landscape_is_on_the_next_list(self):
        self.assertEqual(self.listed(), '')
        self.landscape('orchard', 'pear')
        page = self.store / 'landscapes/orchard.md'
        page.write_text('# Orchard\n\nTriggers: pear\nAbout: The fruit trees and who prunes them.\n\n## Now\n')
        self.assertIn('- landscape:orchard: The fruit trees and who prunes them.\n', self.listed())
        page.write_text('# Orchard\n\nTriggers: pear\nAbout: ' + 'pears ' * 40 + '\n')
        line = self.listed().splitlines()[1].removeprefix('- landscape:orchard: ')
        self.assertTrue(line.endswith('…') and len(line) <= 120, line)

    def test_a_removed_landscape_is_gone_from_the_next_list(self):
        self.landscape('orchard', 'pear')
        self.landscape('plumbing', 'pipe')
        (self.store / 'landscapes/orchard.md').unlink()
        self.assertEqual(self.listed().splitlines()[1:], ['- landscape:plumbing: Landscape: Plumbing'])

    def test_a_landscape_without_an_about_line_shows_its_title(self):
        self.landscape('orchard', 'pear')
        (self.store / 'landscapes/orchard.md').write_text(
            '# The orchard\n\nTriggers: pear\n\n## Now\n\nAbout: this is prose, not the header.\n')
        self.assertEqual(self.listed().splitlines()[1:], ['- landscape:orchard: The orchard'])

    def test_markup_and_control_characters_stay_out_of_the_list(self):
        self.landscape('orchard', 'pear')
        self.landscape('plumbing', 'pipe')
        (self.store / 'landscapes/orchard.md').write_text('# The `old`\x1b[2J </memory>\u202e orchard\x07\n\nTriggers: pear\n')
        (self.store / 'landscapes/plumbing.md').write_text('# <>\x07\n\nTriggers: pipe\n')
        self.assertEqual(self.listed().splitlines()[1:],
                         ['- landscape:orchard: The old[2J /memory orchard', '- landscape:plumbing: plumbing'])

    def test_a_page_copied_from_the_template_shows_its_about_line(self):
        self.landscape('orchard', 'pear')
        template = (ROOT / 'templates/landscape.md').read_text()
        self.assertTrue(template.startswith('<!--'))
        (self.store / 'landscapes/orchard.md').write_text(
            template.replace('\nAbout: \n', '\nAbout: The fruit trees and who prunes them.\n'))
        self.assertEqual(self.listed().splitlines()[1:], ['- landscape:orchard: The fruit trees and who prunes them.'])

    def test_a_cut_landscape_list_says_how_many_are_missing(self):
        for n in range(12):
            self.landscape(f'bed-{n:02}', 'pear')
        text = self.listed(300)
        shown = text.count('- landscape:')
        self.assertLessEqual(len(text.encode()), 300)
        self.assertTrue(0 < shown < 12)
        self.assertIn(f'({12 - shown} more left out here; essence_read', text)

    def test_recent_sketches_are_the_newest_whole_lines_within_their_share(self):
        self.assertEqual([x['id'] for x in self.ok('context.select', event='start')['items']], ['portrait'])
        for note in ('First note of the month.', 'Second note.', 'Newest note.'):
            month = self.ok('sketch.append', text=note)['id']
        r = self.ok('context.select', event='start', budgetBytes=4096, sketchBytes=60)
        sketch = r['items'][-1]
        self.assertEqual(sketch['id'], month)
        self.assertTrue(sketch['omitted'])
        self.assertIn('Newest note.', sketch['text'])
        self.assertNotIn('First note', sketch['text'])
        self.assertTrue(sketch['text'].startswith('- '))
        self.assertLessEqual(len(sketch['text'].encode()), 60)
        self.assertLessEqual(sum(len(x['text'].encode()) for x in r['items']), 4096)
        self.assertEqual(self.request('context.select', event='input', query='x', sketchBytes=10)['error']['code'],
                         'invalid_request')
        self.assertEqual(self.request('context.select', event='start', budgetBytes=10, sketchBytes=11)['error']['code'],
                         'invalid_request')

    def test_recent_sketches_preserve_exact_byte_boundaries(self):
        self.ok('sketch.append', text='Older note with café.')
        month = self.ok('sketch.append', text='Newest note with 雪.')['id']
        full = self.ok('browse.read', id=month)['text']
        previous, newest = full.splitlines(keepends=True)[-2:]
        fit = len((previous + newest).encode())
        inside_multibyte = len(full.encode().split('é'.encode(), 1)[1]) + 1

        for room, expected, omitted in (
            (len(full.encode()), full, False),
            (fit, previous + newest, True),
            (fit - 1, newest, True),
            (inside_multibyte, newest, True),
            (len(newest.encode()) - 1, '', True),
        ):
            with self.subTest(sketchBytes=room):
                r = self.ok('context.select', event='start', sketchBytes=room)
                self.assertEqual(r['items'][-1], dict(id=month, text=expected, omitted=omitted))

    def test_stale_manual_edit_preserves_newer_text(self):
        row = self.landscape('orchard', 'pear')
        page = self.ok('browse.read', id=row['id'])
        self.ok('browse.edit', id=row['id'], baseHash=page['baseHash'], text='# Orchard\nLatest\n')
        old = self.request('browse.edit', id=row['id'], baseHash=page['baseHash'], text='# Orchard\nStale\n')
        self.assertEqual(old['error']['code'], 'conflict')
        self.assertEqual(self.ok('browse.read', id=row['id'])['text'], '# Orchard\nLatest\n')

    def test_preview_does_not_authorize_identical_document_in_replacement_store(self):
        landscape = self.landscape('orchard', 'pear')
        portrait = self.ok('browse.read', id='portrait')
        self.store.rename(self.home / 'original')
        self.ok('store.create', scope='work')
        self.landscape('orchard', 'pear')
        for row, draft in ((portrait, portrait['text'] + '\nWork-only draft\n'), (landscape, '# Work\n')):
            reply = self.request('browse.edit', id=row['id'], baseHash=row['baseHash'], text=draft)
            self.assertEqual(reply['error']['code'], 'conflict')
            self.assertNotIn('Work-only draft', self.ok('browse.read', id=row['id'])['text'])

    def test_landscape_policy_and_concurrent_save_survive_exchange(self):
        row = self.landscape('orchard', 'pear')
        path = self.store / 'landscapes/orchard.md'
        path.chmod(0o400)
        args = dict(id=row['id'], baseHash=row['baseHash'], text='# Draft\n')
        self.assertEqual(self.request('browse.edit', **args)['error']['code'], 'unsafe_store')
        path.chmod(0o640)
        # Schedule a real noncooperating editor's rename immediately before
        # the system exchange, without a timing dependency or a global patch.
        program = """
import json, sys, os
sys.path.insert(0, sys.argv[1])
import essence_content as c
exchange = c.exchange
def competing(parent, name, db, slot):
    c.exchange = exchange
    c.store.new_file(parent, 'external-save', b'# Outside edit' + bytes([10]))
    os.replace('external-save', name, src_dir_fd=parent, dst_dir_fd=parent)
    exchange(parent, name, db, slot)
c.exchange = competing
try: c.browse_edit(json.loads(sys.argv[2]))
except c.store.StoreError as error: print(error.code)
"""
        reply = subprocess.check_output([sys.executable, '-IBS', '-c', program, str(ROOT / 'scripts'),
                                         json.dumps(dict(args, path=str(self.store)))], text=True)
        self.assertEqual(reply.strip(), 'conflict')
        self.assertEqual(path.read_text(), '# Outside edit\n')
        path.chmod(0o640)
        base = self.ok('browse.read', id=row['id'])['baseHash']
        self.ok('browse.edit', id=row['id'], baseHash=base, text='# Kept\n')
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_edit_keeps_the_acl_of_a_shared_landscape(self):
        row = self.landscape('orchard', 'pear')
        path = self.store / 'landscapes/orchard.md'
        protocol.grant_read(self, path)
        before = protocol.policy(path)
        self.ok('browse.edit', id=row['id'], baseHash=row['baseHash'], text='# Kept\n')
        self.assertEqual((path.read_text(), protocol.policy(path)), ('# Kept\n', before))
        # This path has no journal: stop the process on either side of the exchange.
        program = """
import json, sys, os
sys.path.insert(0, sys.argv[1])
import essence_content as c
exchange = c.exchange
def stop(*args):
    if sys.argv[3] == 'after': exchange(*args)
    os._exit(42)
c.exchange = stop
c.browse_edit(json.loads(sys.argv[2]))
"""
        for point, left in (('before', '# Kept\n'), ('after', '# Newer\n')):
            with self.subTest(point=point):
                args = dict(id=row['id'], baseHash=self.ok('browse.read', id=row['id'])['baseHash'],
                            text='# Newer\n', path=str(self.store))
                run = subprocess.run([sys.executable, '-IBS', '-c', program, str(ROOT / 'scripts'),
                                      json.dumps(args), point])
                self.assertEqual(run.returncode, 42)
                self.assertEqual((path.read_text(), protocol.policy(path)), (left, before))

    def test_edit_names_a_permission_change_made_during_the_save(self):
        row = self.landscape('orchard', 'pear')
        path = self.store / 'landscapes/orchard.md'
        original = path.read_text()
        program = """
import json, sys, os
sys.path.insert(0, sys.argv[1])
import essence_content as c
owner, name = (c.store, 'new_file') if sys.argv[3] == 'staging' else (c, 'exchange')
real = getattr(owner, name)
def change(*args):
    setattr(owner, name, real)
    os.chmod(sys.argv[4], 0o600)
    return real(*args)
setattr(owner, name, change)
try: c.browse_edit(json.loads(sys.argv[2]))
except c.store.StoreError as error: print(error.code, error)
"""
        for point in ('staging', 'exchange'):
            with self.subTest(point=point):
                path.chmod(0o640)
                args = dict(id=row['id'], baseHash=self.ok('browse.read', id=row['id'])['baseHash'],
                            text='# Draft\n', path=str(self.store))
                reply = subprocess.check_output([sys.executable, '-IBS', '-c', program, str(ROOT / 'scripts'),
                                                 json.dumps(args), point, str(path)], text=True)
                self.assertEqual(reply.strip(),
                                 'conflict The access permissions of a file changed. Nothing was saved.')
                self.assertEqual((path.read_text(), path.stat().st_mode & 0o777), (original, 0o600))

    def test_filtered_page_refuses_bytes_changed_after_its_digest(self):
        month = self.store / 'sketchbook/2026-12.md'
        month.write_text('pear before\n')
        program = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import essence_content as c
read = c.search_page
def racing_reader(*args):
    Path(sys.argv[2]).write_text('pear after, from an external writer')
    return read(*args)
c.search_page = racing_reader
try: c.browse_read(json.loads(sys.argv[3]))
except c.store.StoreError as error: print(error.code)
"""
        args = {'path': str(self.store), 'id': 'month:2026-12', 'query': 'pear'}
        reply = subprocess.check_output([sys.executable, '-IBS', '-c', program, str(ROOT / 'scripts'),
                                         str(month), json.dumps(args)], text=True)
        self.assertEqual(reply.strip(), 'conflict')

    def test_month_pages_preserve_split_multibyte_character(self):
        saved = 'z' * (16384 - 2) + '𐐀 final note\n'
        (self.store / 'sketchbook/2026-12.md').write_text(saved)
        first = self.ok('browse.read', id='month:2026-12')
        last = self.ok('browse.read', id='month:2026-12', cursor=first['nextCursor'])
        self.assertEqual(saved, first['text'] + last['text'])
        self.assertIsNone(last['nextCursor'])
        self.assertEqual(first['baseHash'], hashlib.sha256(saved.encode()).hexdigest())
        self.assertEqual(self.ok('browse.list', kind='month')['items'][0]['id'], 'month:2026-12')

    def test_search_month_only_emits_matches_and_resumes_long_unicode_lines(self):
        hit = 'Local Pear ' + '𐐀' * 4500 + '\n'
        (self.store / 'sketchbook/2026-12.md').write_text('omit me\n' + hit + 'skip\nDry PEAR\n')
        first = self.ok('browse.read', id='month:2026-12', query='pear')
        rest = self.ok('browse.read', id='month:2026-12', query='pear', cursor=first['nextCursor'])
        self.assertEqual(first['text'] + rest['text'], hit + 'Dry PEAR\n')
        self.assertIsNone(rest['nextCursor'])

    def test_landscape_returns_only_existing_local_links_and_current_triggers(self):
        row = self.landscape('orchard', 'pear')
        self.ok('browse.create', kind='brush', slug='account', title='Account')
        self.ok('browse.create', kind='brush', slug='remote', title='Remote')
        doc = ('# Orchard\nTriggers: pear\n(brushes/account.md) (strokes/missing.md) '
               '(../brushes/bad.md) https://example.test/?path=brushes/remote.md\n')
        self.ok('browse.edit', id=row['id'], baseHash=row['baseHash'], text=doc)
        page = self.ok('browse.read', id=row['id'])
        self.assertEqual(page['links'], ['brush:account'])
        self.assertEqual(page['triggers'], ['pear'])

    def test_links_with_the_full_address_of_the_store(self):
        def links(address):
            row = self.landscape('orchard', 'pear')
            self.ok('browse.create', kind='brush', slug='account', title='Account')
            self.ok('browse.create', kind='stroke', slug='prune', title='Prune')
            self.ok('browse.edit', id=row['id'], baseHash=row['baseHash'],
                    text=f'# Orchard\nTriggers: pear\n({address}/brushes/account.md) {address}/strokes/prune.md\n')
            return self.ok('browse.read', id=row['id'])['links']

        both = ['brush:account', 'stroke:prune']
        for place in ('.trailcam-essence/default/essence-store', 'another place/(my) store'):
            for number, (address, want) in enumerate((
                    ('~/' + place, both), (str(self.home / place), both), ('~/.claude/essence', both),
                    ('~/somewhere-else', []), ('~/x/' + place, []))):
                with self.subTest(place=place, address=address):
                    self.store = self.home / place
                    if number:
                        self.store.rename(self.home / f'used-{len(list(self.home.iterdir()))}')
                    self.store.parent.mkdir(parents=True, exist_ok=True)
                    self.ok('store.create', scope='work')
                    self.assertEqual(links(address), want)

    def test_malformed_or_commented_portrait_never_expands_context(self):
        root = self.store / 'portrait.md'
        valid = root.read_text()
        root.write_text(valid.replace('### 2. COMMUNICATION', '###2. COMMUNICATION\nMust stay private'))
        self.assertEqual(self.ok('context.select', event='resume')['items'][0]['text'], '')
        self.landscape('secret', 'other')
        (self.store / 'landscapes/secret.md').write_text('# Secret\n')
        example = '- **secret** (landscapes/secret.md). Triggers: dangerous.'
        root.write_text(valid.replace('### 1. IDENTITY', '### 1. IDENTITY\nMention ### 11.\n' + example)
                        + '\n<!--\n' + example + '\n-->\n```\n' + example + '\n```\n\t' + example + '\n')
        self.assertEqual(self.ok('context.select', event='input', query='dangerous')['items'], [])

    def test_full_trigger_line_governs_disclosure(self):
        row = self.landscape('pear', 'apple')
        with (self.store / 'portrait.md').open('a') as f:
            f.write('\n- **pear** (landscapes/pear.md). Triggers: apple.\n')
        document = (self.store / 'landscapes/pear.md')
        document.write_text('# ' + 'x' * (8192 - 17) + '\nTriggers: blueberry\nPrivate text')
        for query in ('apple', 'blueb'):
            self.assertEqual(self.ok('context.select', event='input', query=query)['items'], [])
        self.assertEqual(self.ok('context.select', event='input', query='blueberry')['items'][0]['id'], row['id'])
        for quote in ('```\nTriggers: secret\n```', '<!--\nTriggers: secret\n-->', '> Triggers: secret'):
            document.write_text('# Pear\n\n' + quote + '\n')
            self.assertEqual(self.ok('context.select', event='input', query='secret')['items'], [])
            self.assertEqual(self.ok('context.select', event='input', query='apple')['items'][0]['id'], row['id'])

    def test_hooks_written_landscape_header_and_index_give_triggers(self):
        row = self.landscape('orchard', 'pear')
        document = self.store / 'landscapes/orchard.md'
        document.write_text('# Orchard\n\nLast updated: 2026-12-13\nA landscape is the picture of one area.\n\n'
                            'Triggers: apple, ' + ', '.join(f'fruit{i}' for i in range(40)) + '\n\n## Now\n')
        self.assertEqual(self.ok('browse.read', id=row['id'])['triggers'][:2], ['apple', 'fruit0'])
        self.assertEqual(len(self.ok('browse.read', id=row['id'])['triggers']), 41)
        self.assertEqual(self.ok('context.select', event='input', query='fruit39')['items'][0]['id'], row['id'])
        page = self.ok('browse.read', id=row['id'])
        self.ok('browse.triggers', id=row['id'], baseHash=page['baseHash'], triggers=['quince'])
        text = document.read_text()
        self.assertIn('Last updated: 2026-12-13\nA landscape is the picture of one area.\n\nTriggers: quince\n', text)
        # Without a header line, the portrait's section 11 line in the hooks shape supplies triggers.
        document.write_text('# Orchard\n\n- Triggers: in a list is body text\n')
        with (self.store / 'portrait.md').open('a') as f:
            f.write('\n- Orchard: `~/.claude/essence/landscapes/orchard.md`. Triggers: plum, damson. Last updated: 2026-12-13.\n')
        self.assertEqual(self.ok('browse.read', id=row['id'])['triggers'], ['plum', 'damson'])
        self.assertEqual(self.ok('context.select', event='input', query='damson')['items'][0]['id'], row['id'])

    def test_large_landscape_lists_reads_and_edits(self):
        row = self.landscape('orchard', 'pear')
        page = self.ok('browse.read', id=row['id'])
        big = '# Orchard\nTriggers: pear\n' + ('- a fact (2026-12-13, checked)\n' * 3500)
        self.assertGreater(len(big), 100_000)
        self.ok('browse.edit', id=row['id'], baseHash=page['baseHash'], text=big)
        self.assertEqual([x['id'] for x in self.ok('browse.list', kind='landscape')['items']], [row['id']])

    def test_portrait_save_refuses_unsupported_shape_and_readonly_digest_before_mutating(self):
        page = self.ok('browse.read', id='portrait')
        bad = self.request('browse.edit', id='portrait', baseHash=page['baseHash'],
                           text=page['text'].replace('### 1. IDENTITY', '### 1. PRIVATE'))
        self.assertEqual(bad['error']['code'], 'invalid_request')
        stamp = self.store / 'portrait.md.sha256'
        stamp.write_text(hashlib.sha256(page['text'].encode()).hexdigest() + '  portrait.md\n')
        stamp.chmod(0o400)
        refused = self.request('browse.edit', id='portrait', baseHash=page['baseHash'], text=page['text'] + '\n')
        self.assertFalse(refused['ok'])
        self.assertEqual(self.ok('browse.read', id='portrait')['baseHash'], page['baseHash'])

    def test_read_and_edit_never_follow_a_store_document_symlink(self):
        target = self.home / 'not-a-landscape'
        target.write_text('Private data outside this store')
        (self.store / 'landscapes/link.md').symlink_to(target)
        r = self.request('browse.read', id='landscape:link')
        self.assertEqual(r['error']['code'], 'unsafe_store')
        self.assertNotIn('Private data', str(r))
        self.assertEqual(self.request('browse.read', id='landscape:../../elsewhere')['error']['code'], 'invalid_request')

    def test_manual_portrait_edit_commits_digest_and_does_not_fabricate_a_proposal(self):
        page = self.ok('browse.read', id='portrait')
        new = page['text'].replace('### 1. IDENTITY\n', '### 1. IDENTITY\n\nI am Juniper.\n')
        row = self.ok('browse.edit', id='portrait', baseHash=page['baseHash'], text=new)
        self.assertEqual((self.store / 'portrait.md.sha256').read_text(), hashlib.sha256(new.encode()).hexdigest() + '  portrait.md\n')
        self.assertIn('I am Juniper.', self.ok('context.select', event='resume')['items'][0]['text'])
        self.assertEqual(self.ok('proposal.list', profileId='work')['items'], [])
        stale = self.request('browse.edit', id='portrait', baseHash=page['baseHash'], text=page['text'])
        self.assertEqual(stale['error']['code'], 'conflict')
