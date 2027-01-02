"""Browsable memory and bounded context. Only logical document IDs reach the filesystem."""
from contextlib import contextmanager, nullcontext, suppress
import hashlib
from itertools import islice
import os
from pathlib import Path
import re
import secrets
import stat
import unicodedata

import essence_cards as cards
import essence_pages as pages
import essence_ranking as ranking
import essence_sketch as sketch
import essence_store as store
from essence_pages import SLUG, TRIGGER_LINE
from essence_platform import exchange
from essence_proposal import image


FOLDERS = {'portrait': None, 'stories': None, 'landscape': 'landscapes', 'stroke': 'strokes', 'brush': 'brushes',
           'month': 'sketchbook', 'cards': 'cards', 'history': 'history'}
LIMIT = {'portrait': 256_000, 'stories': 4 * 1024 * 1024, 'landscape': 256_000, 'month': 16 * 1024 * 1024,
         'stroke': 128_000, 'brush': 128_000, 'cards': 256_000, 'history': 4 * 1024 * 1024}
# The two kinds that are one file in the store itself. Stories is optional and has no write operation.
SINGLE = {'portrait': 'portrait.md', 'stories': 'stories.md'}
PAGE = 16_384
TEMPLATES = Path(__file__).resolve().parents[1] / 'templates'
CAPABILITIES = {'browse': 1, 'context': 1, 'recentSketches': 1, 'localSearch': 1, 'sectionRead': 1, 'cards': 1,
                'landscapeList': 1, 'landscapeShortlist': 1, 'stories': 1, 'userName': 1, 'humanEdit': 1}
# A landscape page up to this many characters is handed over whole; of a longer one, only the start.
WHOLE_PAGE, PAGE_START, BEST_CARDS = 10_000, 3_072, 5


def invalid():
    raise store.StoreError('invalid_request', 'Select a listed document and valid content or page.')


def text(value, limit, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or '\x00' in value:
        invalid()
    try:
        if len(value.encode()) > limit:
            invalid()
    except UnicodeEncodeError:
        invalid()
    return value


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        invalid()
    return value


def split_id(identifier):
    text(identifier, 150)
    if identifier in SINGLE:
        return identifier, SINGLE[identifier]
    kind, sep, slug = identifier.partition(':')
    if not sep or kind not in FOLDERS or kind in SINGLE or not SLUG.fullmatch(slug):
        invalid()
    if kind == 'month' and not store.MONTH.fullmatch(slug + '.md'):
        invalid()
    return kind, slug + '.md'


@contextmanager
def folder(root, kind):
    if kind in SINGLE:
        yield root
    else:
        with store.fd_at(root, FOLDERS[kind], os.O_RDONLY | os.O_DIRECTORY) as fd:
            yield fd


@contextmanager
def reading(path):
    with store.open_store(path) as root:
        if store.read_meta(root) is not None:
            store.require_native(root)
        elif store.inspect_fd(root, path)['kind'] != 'legacy':
            raise store.StoreError('not_store', 'Choose a store containing an Essence portrait.')
        yield root


def read_bytes(root, identifier):
    kind, leaf = split_id(identifier)
    with folder(root, kind) as fd:
        return store.read_at(fd, leaf, LIMIT[kind])


def decoded(data):
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        raise store.StoreError('invalid_request', 'This document must be UTF-8 text.')


def hashed(data):
    return hashlib.sha256(data).hexdigest()


def edit_base(root, identifier, revision):
    st = os.fstat(root)
    meta = store.read_meta(root)
    return hashed(f'{st.st_dev}:{st.st_ino}:{meta["storeId"] if meta else ""}:{identifier}:{revision}'.encode())


def ids(root, kind):
    if kind == 'portrait':
        return ['portrait']
    if kind == 'stories':
        return ['stories'] if SINGLE[kind] in store.names_at(root) else []
    try:
        with folder(root, kind) as fd:
            return [kind + ':' + name[:-3] for name in store.names_at(fd) if name.endswith('.md')
                    and SLUG.fullmatch(name[:-3]) and (kind != 'month' or store.MONTH.fullmatch(name))]
    except FileNotFoundError:
        return []


def portrait_section(portrait, index):
    from essence_proposal_schema import InvalidPortrait, section_heads
    try:
        heads = section_heads(portrait)
    except InvalidPortrait:
        return ''
    if index >= len(heads):
        return ''  # A portrait that holds only the Identity.
    return portrait[heads[index].start():heads[index + 1].start() if index + 1 < len(heads) else None]


# Old portraits place the landscape index in section 11. Never interpret a link as a path.
INDEX_LINE = re.compile(r'^ {0,3}-[ \t]+(?:\*\*[^*\n]+\*\*[ \t]+\((?:~/\.claude/essence/)?landscapes/([a-z0-9_-]+)\.md\)'
                        r'|[^`*\n]+?:[ \t]+`(?:~/\.claude/essence/)?landscapes/([a-z0-9_-]+)\.md`)'
                        r'\.[ \t]+Triggers:[ \t]*(.*?)(?:\.[ \t]+Last updated:.*|\.?)$', re.I)
TERMS = 64


def old_index(portrait):
    section = re.sub(r'<!--.*?-->', '', portrait_section(portrait, 10), flags=re.S)
    result = {}
    fence = ''
    for line in section.splitlines():
        if fence:
            if re.fullmatch(r' {0,3}' + fence[0] + '{' + str(len(fence)) + r',}[ \t]*', line):
                fence = ''
            continue
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if marker:
            fence = marker[1]
        elif match := INDEX_LINE.fullmatch(line):
            result[match[1] or match[2]] = [w.strip() for w in match[3].split(',') if w.strip()][:TERMS]
    return result


def landscape_terms(header, slug, fallback):
    explicit = TRIGGER_LINE.match(header)
    return ([w.strip() for w in explicit[2].split(',') if w.strip()][:TERMS]
            if explicit else fallback.get(slug, []))


def landscape_state(root, leaf, data):
    source = decoded(data)
    fallback = {} if TRIGGER_LINE.search(source) else old_index(decoded(read_bytes(root, 'portrait')))
    triggers = landscape_terms(source, leaf[:-3], fallback)
    # A legacy index edit changes what this user is editing even if the
    # landscape itself is unchanged. NUL cannot occur in native editing input.
    base = hashed(data + b'\x00' + ','.join(triggers).encode()) if fallback.get(leaf[:-3]) else hashed(data)
    return triggers, edit_base(root, 'landscape:' + leaf[:-3], base)


def info(root, identifier, fallback):
    kind, leaf = split_id(identifier)
    item = {'id': identifier, 'kind': kind, 'title': kind.title() if kind in SINGLE else leaf[:-3]}
    with folder(root, kind) as parent, store.fd_at(parent, leaf, os.O_RDONLY) as fd:
        store.private_file(fd, LIMIT[kind])
        if kind in ('month', 'cards', 'history'):
            return item
        if kind == 'landscape':
            with os.fdopen(fd, 'rb', closefd=False) as source:
                header = decoded(source.read(LIMIT[kind] + 1))
        else:
            header = os.read(fd, 8192).decode('utf-8', 'ignore')
    if heading := pages.title(header):
        item['title'] = heading
    if kind == 'landscape':
        item['triggers'] = landscape_terms(header, leaf[:-3], fallback)
    return item


def browse_list(a):
    kind = a.get('kind')
    if kind is not None and (not isinstance(kind, str) or kind not in FOLDERS):
        invalid()
    start = integer(a.get('cursor', 0), 0, len(FOLDERS) * store.LIMIT_FILES)
    with reading(a['path']) as root:
        all_ids = [item for k in ([kind] if kind else FOLDERS) for item in ids(root, k)]
        page = all_ids[start:start + 32]
        fallback = old_index(decoded(read_bytes(root, 'portrait'))) if any(i.startswith('landscape:') for i in page) else {}
        selection = {}
        if kind == 'month':
            latest = max((i.removeprefix('month:') for i in all_ids), default='')
            active = sketch.active_month(latest, sketch.clock()[0].strftime('%Y-%m'))
            selection['activeMonth'] = 'month:' + active if active else None
        return {**selection, 'items': [info(root, i, fallback) for i in page],
                'nextCursor': start + len(page) if start + len(page) < len(all_ids) else None}


def references(path):
    """Links to strokes and brushes: relative, with the store's own address, or with the first one, which old pages keep."""
    own, home = os.path.normpath(path) + '/', os.path.expanduser('~').rstrip('/') + '/'
    full = {'~/.claude/essence/', own} | ({'~/' + own[len(home):]} if own.startswith(home) else set())
    return re.compile(r'(?:^|[\s(])(?:' + '|'.join(map(re.escape, sorted(full))) +
                      r')?(strokes|brushes)/([A-Za-z0-9][A-Za-z0-9_-]{0,119})\.md(?=$|[\s)])', re.M)


def linked(root, path, data):
    links = {}
    for match in references(path).finditer(decoded(data)):
        group, slug = match.groups()
        kind = 'stroke' if group == 'strokes' else 'brush'
        key = kind + ':' + slug
        if key not in links:
            try:
                with folder(root, kind) as parent, store.fd_at(parent, slug + '.md', os.O_RDONLY) as fd:
                    store.private_file(fd, LIMIT[kind])
            except FileNotFoundError:
                continue
            links[key] = None
            if len(links) == 64:
                break
    return list(links)


def page_end(data, room):
    end = min(len(data), room)
    while end and end < len(data) and data[end] & 0xc0 == 0x80:
        end -= 1
    return end


def search_page(stream, query, start):
    result = bytearray()
    for line in stream:
        pos = stream.tell() - len(line)
        if pos + len(line) <= start or query not in decoded(line).casefold():
            continue
        offset = max(start - pos, 0)
        chunk = memoryview(line)[offset:]
        end = page_end(chunk, PAGE - len(result))
        result.extend(chunk[:end])
        if end < len(chunk):
            return decoded(result), pos + offset + end
    return decoded(result), None


def sections(data, title):
    """Every section whose heading reads `title`, as browse.search reports it: up to the next heading of the
    same or a higher level. Each gives its heading's line, the byte cursor to read the whole file from there,
    and one page of its text."""
    found, open_, fence, offset = [], None, None, 0
    for number, raw in enumerate(data.splitlines(keepends=True), 1):
        line = decoded(raw).rstrip('\r\n')
        heading = None
        if marker := SEARCH_FENCE.fullmatch(line):
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = None
        elif fence is None:
            heading = SEARCH_HEADING.fullmatch(line)
        if heading:
            level = len(line.lstrip(' ')) - len(line.lstrip(' ').lstrip('#'))
            if open_ and level <= open_['level']:
                open_['end'], open_ = offset, None
            if heading[1][:160] == title:
                open_ = {'line': number, 'start': offset, 'level': level, 'end': len(data)}
                found.append(open_)
        offset += len(raw)
    result = []
    for s in found:
        body = data[s['start']:s['end']]
        end = page_end(body, PAGE)
        result.append({'line': s['line'], 'cursor': s['start'], 'text': decoded(body[:end]),
                       'truncated': end < len(body)})
    return result


def aged(data, start, size):
    """One page of a landscape or cards file with the age of each dated line; cursors stay those of the file."""
    lo = len(decoded(data[:start]))
    return cards.aged(decoded(data), cards.now(), lo, lo + len(decoded(data[start:start + size])))


def human_revision(root, identifier, base, st):
    # A newer inode or in-place write of the same bytes is not the revision the person saw.
    return edit_base(root, identifier, f'{base}:{st.st_dev}:{st.st_ino}:{st.st_ctime_ns}')


def human_kind(a, kind):
    """Opt-in only: never route Identity, a filtered view, or a legacy trigger edit here."""
    if 'human' not in a:
        return False
    if (a['human'] is not True or kind not in ('landscape', 'stroke', 'month')
            or any(k in a for k in ('query', 'section', 'ages', 'triggers'))):
        invalid()
    return True


def require_active_month(book, leaf):
    active = sketch.active_month(sketch.latest_month(book), sketch.clock()[0].strftime('%Y-%m'))
    if active != leaf[:-3]:
        store.conflict('The active sketchbook changed. Reopen Memory before editing.')


def browse_read(a):
    identifier = a['id']
    kind, leaf = split_id(identifier)
    human = human_kind(a, kind)
    query = section = None
    if 'query' in a:
        if kind != 'month' or 'section' in a:
            invalid()
        query = text(a['query'], 256).casefold()
    if 'section' in a:
        section = text(a['section'], 640).strip()
        if '\n' in section or '\r' in section:
            invalid()
    ages = a.get('ages', False)
    if type(ages) is not bool:
        invalid()
    ages = ages and kind in ('landscape', 'cards')
    with reading(a['path']) as root, folder(root, kind) as parent, store.fd_at(parent, leaf, os.O_RDONLY) as fd:
        if human and kind == 'month':
            require_active_month(parent, leaf)
        initial = store.private_file(fd, LIMIT[kind])
        size = initial.st_size
        def check_snapshot():
            if os.fstat(fd).st_ctime_ns != initial.st_ctime_ns:
                store.conflict('This document changed while reading. Open it again.')
        start = integer(a.get('cursor', 0), 0, size)
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            detail = {}
            if kind in ('landscape', 'stroke', 'cards'):
                data = stream.read()
                if kind != 'cards':
                    detail['links'] = linked(root, a['path'], data)
                if kind == 'landscape':
                    detail['triggers'], base = landscape_state(root, leaf, data)
                else:
                    base = hashed(data)
                page = data[start:start + PAGE + 1]
            else:
                digest = hashlib.sha256()
                while chunk := stream.read(65536):
                    digest.update(chunk)
                base = digest.hexdigest()
                if kind == 'portrait':
                    base = edit_base(root, identifier, base)
                if section is not None:
                    stream.seek(0)
                    data = stream.read()
                if query is not None:
                    stream.seek(0)
                    value, cursor = search_page(stream, query, start)
                    check_snapshot()
                    return {'id': identifier, 'text': value, 'baseHash': base, 'nextCursor': cursor}
                stream.seek(start)
                page = stream.read(PAGE + 1)
        check_snapshot()
        if human:
            base = human_revision(root, identifier, base, initial)
        if section is not None:
            # Two headings with the same text: both are returned, each with its line number.
            found = sections(data, section)
            if ages:
                for item in found:
                    item['text'] = aged(data, item['cursor'], len(item['text'].encode()))
            return {'id': identifier, 'section': section, 'sections': found, 'baseHash': base, **detail}
        end = page_end(page, PAGE)
        return {'id': identifier, 'text': aged(data, start, end) if ages else decoded(page[:end]), 'baseHash': base, **detail,
                'nextCursor': start + end if start + end < size else None}


def terms(values):
    if not isinstance(values, list) or len(values) > TERMS:
        invalid()
    for term in values:
        text(term, 80)
        if any(c in term for c in '\r\n,<>`') or term != term.strip():
            invalid()
    return list(dict.fromkeys(values))


def set_terms(content, values):
    line = 'Triggers: ' + ', '.join(terms(values))
    if match := TRIGGER_LINE.match(content):
        return content[:match.start(1)] + line + content[match.end(1):]
    return line + '\n\n' + content


def replace_at(parent, leaf, data, expected, db, limit):
    from essence_journal import check_policy
    # Exchange rather than replace: a lock-free editor's inode is never
    # unlinked. Keep the displaced inode (including later writes to open FDs).
    if not expected[4] & stat.S_IWUSR:
        store.unsafe(store.path_at(parent, leaf), 'owner is not allowed to write')
    slot = 'previous-landscape-' + secrets.token_hex(16)
    exchanged = False
    try:
        # No journal here: the copy needs its final mode and ACL before the exchange.
        with store.fd_at(parent, leaf, os.O_RDONLY) as src:
            store.new_file(db, slot, data, src)
        staged = image(db, slot, limit)[1]
        current = image(parent, leaf, limit)[1]
        if current != expected:
            check_policy(current, expected)
            store.conflict('Document changed before saving. Reopen it.')
        os.fsync(db)
        exchange(parent, leaf, db, slot)
        exchanged = True
        os.fsync(parent)
        os.fsync(db)
        live = image(parent, leaf, limit)[1]
        try:
            displaced = image(db, slot, limit)[1]
        except (OSError, store.StoreError):
            # A racing replacement may itself be unreadable or a symlink. It
            # is not our expected inode; restore the name without opening it.
            displaced = None
        if displaced != expected:
            if live == staged:
                exchange(parent, leaf, db, slot)
                os.fsync(parent)
                os.fsync(db)
                check_policy(displaced, expected)
            store.conflict('A concurrent document save was retained. Reopen the document.')
        if live != staged:
            store.conflict('The document changed during publication. Reopen the document.')
        # Return only the revision we published, never a subsequent editor's replacement inode.
        published = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
        if (published.st_dev, published.st_ino, published.st_mtime_ns) != tuple(staged[:3]):
            store.conflict('The document changed during publication. Reopen the document.')
        return published
    finally:
        if not exchanged:
            with suppress(FileNotFoundError):
                os.unlink(slot, dir_fd=db)


def browse_create(a):
    kind = a['kind']
    if kind not in ('landscape', 'stroke', 'brush') or not isinstance(a['slug'], str):
        invalid()
    identifier = kind + ':' + a['slug']
    _, leaf = split_id(identifier)
    title = text(a['title'], 128)
    if any(c in title for c in '\r\n') or (kind != 'landscape' and a.get('triggers')):
        invalid()
    template = (TEMPLATES / (kind + '.md')).read_text(encoding='utf8')
    # Template authoring instructions in the leading HTML comment are not memory.
    body = re.sub(r'<!--.*?-->\n?', '', template, flags=re.S).lstrip()
    content = body.replace('~/.claude/essence/', '').replace(': NAME', ': ' + title, 1)
    if kind == 'landscape':
        content = set_terms(content.replace('YYYY-MM-DD', cards.stamp(cards.now()), 1), a.get('triggers', []))
    data = content.encode()
    with store.open_store(a['path'], exclusive=True) as root:
        store.require_native(root)
        try:
            store.mkdir_at(root, FOLDERS[kind])
            os.fsync(root)
        except FileExistsError:
            pass
        with folder(root, kind) as fd:
            # Link a fully written file atomically, without replacing an existing document.
            tmp = '.essence-new-' + secrets.token_hex(12)
            store.new_file(fd, tmp, data)
            try:
                os.link(tmp, leaf, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except FileExistsError:
                store.conflict('A document with that ID already exists.')
            finally:
                os.unlink(tmp, dir_fd=fd)
            os.fsync(fd)
            base = landscape_state(root, leaf, data)[1] if kind == 'landscape' else hashed(data)
    return {'id': identifier, 'baseHash': base}


def save_portrait(a, change):
    """Journal the portrait that change(root, bytes) returns. history.undo takes the returned transactionId."""
    import essence_changes as changes
    import essence_journal as journal
    with changes.transaction(a, create=True) as (root, db, identity, _):
        before, portrait_id = journal.image(root, *journal.FILES['portrait'])
        if before is None:
            store.unsafe('portrait.md', 'missing')
        after = change(root, before)
        event = {'kind': 'edit', 'transactionId': changes.opaque()}
        journal.commit(root, db, identity, journal.event_names(db), event,
                       {'portrait': (before, after)}, {'portrait': portrait_id})
        return {'id': 'portrait', 'baseHash': edit_base(root, 'portrait', hashed(after)),
                'transactionId': event['transactionId']}


# The one line of the portrait an agent may change: the first line under the Identity heading.
NAME_LABEL = "**The user's name:** "
NAME_FIELD = re.compile(r'### 1\. IDENTITY[ \t]*\r?\n(?:[ \t]*\r?\n)*' + re.escape(NAME_LABEL) + r'([^\r\n]*)')
# Letters and marks that show nothing: they could hide text in a name.
INVISIBLE = re.compile('[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]')


def plain_name(value):
    """A person's name and nothing else, so this can never write other text into the Identity."""
    from essence_proposal_schema import CREDENTIAL, _scan
    if (not isinstance(value, str) or not 1 <= len(value) <= 80 or value != ' '.join(value.split())
            or len(value.split()) > 8 or not any(c.isalpha() for c in value) or INVISIBLE.search(value)
            or any(unicodedata.category(c)[0] not in 'LM' and not c.isdecimal() and c not in " .,'’-" for c in value)
            or re.search(r'\w\.\w{2}', value)  # A web address.
            or any(p.search(value) for p in (_scan.INSTRUCTION, _scan.SECRET, CREDENTIAL))):
        raise store.StoreError('invalid_request', "Send only the user's name: one line, at most 80 characters and "
                               '8 words, with letters, digits, spaces, periods, commas, apostrophes and hyphens.')
    return value


def set_name(a):
    """Put the user's name in its field of the Identity. Every other byte of the portrait stays."""
    name = plain_name(a['name'])

    def change(root, before):
        content = decoded(before)
        identity = portrait_section(content, 0)
        field = NAME_FIELD.match(identity)
        if not field or content.count(NAME_LABEL.strip()) != 1:
            raise store.StoreError('refused', f'The Identity needs one line "{NAME_LABEL}..." right under its heading. '
                                   'Nothing was changed.')
        old = field[1].rstrip(' \t')
        try:
            if old:
                plain_name(old)
        except store.StoreError:
            raise store.StoreError('refused', 'The name line holds more than a plain name. Edit the portrait yourself. '
                                   'Nothing was changed.') from None
        start = content.index(identity)
        named = identity[:field.start(1)] + name + identity[field.start(1) + len(old):]
        after = content[:start] + named + content[start + len(identity):]
        if portrait_section(after, 0) != named or len(after.encode()) > LIMIT['portrait']:
            raise store.StoreError('refused', 'The portrait would not be valid with this name. Nothing was changed.')
        return after.encode()
    return save_portrait(a, change)


def browse_edit(a):
    identifier = a['id']
    kind, leaf = split_id(identifier)
    human = human_kind(a, kind)
    if not human and (kind not in ('portrait', 'landscape') or ('triggers' in a and kind != 'landscape')):
        invalid()
    text(a['baseHash'], 64)
    if kind == 'portrait':
        from essence_proposal_schema import InvalidPortrait, MAX_PORTRAIT, section_heads
        content = text(a['text'], MAX_PORTRAIT)
        try:
            section_heads(content)
        except InvalidPortrait:
            raise store.StoreError('invalid_request', 'Keep the heading ### 1. IDENTITY visible. '
                                   'A portrait has that section alone, or all eleven in order.')
        def change(root, before):
            if edit_base(root, identifier, hashed(before)) != a['baseHash']:
                store.conflict('This portrait changed. Open it again before editing.')
            return content.encode()
        return save_portrait(a, change)
    with store.open_store(a['path'], exclusive=True) as root:
        store.require_native(root)
        with folder(root, kind) as fd, (sketch.book_lock(fd) if kind == 'month' else nullcontext()):
            if kind == 'month':
                require_active_month(fd, leaf)
            before, expected = image(fd, leaf, LIMIT[kind])
            if expected is None:
                store.conflict('This document no longer exists.')
            def base(data):
                return landscape_state(root, leaf, data)[1] if kind == 'landscape' else hashed(data)
            revision = base(before)
            if human:
                revision = human_revision(root, identifier, revision, os.stat(leaf, dir_fd=fd, follow_symlinks=False))
            if revision != a['baseHash']:
                store.conflict('This document changed. Open it again before editing.')
            content = set_terms(decoded(before), a['triggers']) if 'triggers' in a else text(a['text'], LIMIT[kind])
            after = text(content, LIMIT[kind]).encode()
            from essence_journal import state
            with state(root, True) as db:
                published = replace_at(fd, leaf, after, expected, db, LIMIT[kind])
            checksum = base(after)
            if human:
                checksum = human_revision(root, identifier, checksum, published)
    return {'id': identifier, 'baseHash': checksum}


def all_cards(root):
    return {(i, n): card for i in ids(root, 'cards') for n, card in enumerate(cards.parse(decoded(read_bytes(root, i))))}


def ranked(root, counts=None):
    """({id: text}, their counted trigger words) of all landscapes."""
    fallback = old_index(decoded(read_bytes(root, 'portrait')))
    texts = {i: decoded(read_bytes(root, i)) for i in ids(root, 'landscape')}
    return texts, ranking.Pages(texts, {i: landscape_terms(text, i[10:], fallback) for i, text in texts.items()}, counts)


def best_landscape(root, query):
    """(id, text) of the one landscape the message is about, or None."""
    texts, words = ranked(root)
    best, _ = ranking.rank(words, query)
    return (best, texts[best]) if best else None


def shortlisted(root, query, a):
    """(page, extra): like best_landscape, with the pages worth asking a model about and the counted words."""
    texts, words = ranked(root, a.get('counts'))
    best, few = ranking.rank(words, query, [(turn['role'], turn['text']) for turn in a.get('conversation', [])])
    extra = {'shortlist': [{'id': i, 'about': pages.summary(texts[i], i[10:])} for i in few]}
    if words.fresh and len((counts := words.counts).encode()) <= ranking.COUNTS_BYTES:
        extra['counts'] = counts
    return (best, texts[best]) if best else None, extra


def landscape_list(root, room):
    """Every landscape with its one-line description, made from the files each time."""
    texts = {}
    for i in ids(root, 'landscape'):
        try:
            texts[i[10:]] = read_bytes(root, i).decode('utf-8', 'replace')
        except FileNotFoundError:
            continue
        except store.StoreError:
            texts[i[10:]] = ''  # One unreadable page must not cost the session its Identity.
    return pages.listing(texts, room)


def pick(root, query, budget, a):
    """The best matching landscape page, or the one the host chose, and the best few cards; nothing without a good
    match."""
    at, items, omitted, extra = cards.now(), [], [], {}
    if 'landscape' in a:
        page = a['landscape'], decoded(read_bytes(root, a['landscape']))
    elif a.get('shortlist'):
        page, extra = shortlisted(root, query, a)
    else:
        page = best_landscape(root, query)
    if page:
        text = page[1]
        data = cards.aged(text, at).encode()
        room = budget if len(text) <= WHOLE_PAGE else min(budget, PAGE_START)
        end = page_end(data, room)
        items.append({'id': page[0], 'text': decoded(data[:end]), 'omitted': end < len(data)})
        budget -= end
    known, chosen = all_cards(root), {}
    for key in cards.best(query, {key: card.words for key, card in known.items()}, BEST_CARDS):
        text = known[key].render(at)
        # One item per cards file; its cards are separated by a blank line.
        size = len(text.encode()) + 1
        if size > budget:
            omitted.append(key[0])
            continue
        budget -= size
        chosen.setdefault(key[0], []).append(text)
    items += [{'id': i, 'text': '\n'.join(texts), 'omitted': False} for i, texts in chosen.items()]
    return {'items': items, 'omittedIds': list(dict.fromkeys(i for i in omitted if i not in chosen)), **extra}


def cards_before(a):
    """The cards to show before an action: a pull request merge (told from a shell command), a new agent
    (build) or a message to a running agent (orders)."""
    if ('command' in a) == ('before' in a):
        invalid()
    if 'command' in a:
        from essence_hooks import merges
        if not isinstance(a['command'], str):
            invalid()
        moment = 'merge' if merges(a['command']) else None
    else:
        moment = a['before']
        if moment not in cards.MOMENTS:
            invalid()
    with reading(a['path']) as root:
        at = cards.now()
        return {'cards': [{'id': i, 'text': card.render(at)} for (i, _), card in all_cards(root).items()
                          if card.before == moment] if moment else []}


def check_ranking(a):
    """The optional arguments of a message with cards: shortlist, conversation, counts and landscape."""
    if a['event'] != 'input' or a.get('cards') is not True or type(a.get('shortlist', False)) is not bool:
        invalid()
    if 'landscape' in a and split_id(a['landscape'])[0] != 'landscape':
        invalid()
    if 'counts' in a:
        text(a['counts'], ranking.COUNTS_BYTES)
    conversation = a.get('conversation', [])
    if not isinstance(conversation, list) or len(conversation) > 64:
        invalid()
    for turn in conversation:
        if not isinstance(turn, dict) or turn.keys() != {'role', 'text'} or turn['role'] not in ('user', 'assistant'):
            invalid()
        text(turn['text'], 64000)


def context_select(a):
    event = a['event']
    if event not in ('start', 'resume', 'switch', 'compact', 'input'):
        invalid()
    action = a.get('actionLandscape')
    if action is not None and split_id(action)[0] != 'landscape':
        invalid()
    budget = integer(a.get('budgetBytes', 16384), 1, 65536)
    sketch_bytes = integer(a.get('sketchBytes', 0), 0, budget)
    list_bytes = integer(a['listBytes'], 256, budget) if 'listBytes' in a else 0
    if (sketch_bytes or list_bytes) and event == 'input':
        invalid()
    message = text(a.get('query', ''), 64000, empty=True)
    query = message.casefold()
    if a.keys() & {'shortlist', 'conversation', 'counts', 'landscape'}:
        check_ranking(a)
    with_cards = a.get('cards', False)
    if type(with_cards) is not bool:
        invalid()
    with reading(a['path']) as root:
        snapshots, selected, extra = {}, [], {}
        if event == 'input':
            if not query:
                return {'items': [], 'omittedIds': []}
            if with_cards:
                return pick(root, message, budget, a)
            fallback = old_index(decoded(read_bytes(root, 'portrait')))
            for i in ids(root, 'landscape'):
                # Use exactly the bytes whose trigger matched, even for a legacy
                # harness that does not participate in our directory lock.
                data = read_bytes(root, i)
                triggers = landscape_terms(decoded(data), i.partition(':')[2], fallback)
                if any(w.casefold() in query for w in triggers if w):
                    if len(selected) < 16:
                        snapshots[i] = data
                    selected.append(i)
                    if len(selected) == 80:
                        break
        else:
            portrait = read_bytes(root, 'portrait')
            identity = snapshots['portrait'] = portrait_section(decoded(portrait), 0).encode()
            more = not identity or not portrait.endswith(identity)  # Sections after the Identity.
            selected = ['portrait'] + ([action] if action else [])
            if list_bytes:
                extra['landscapeList'] = landscape_list(root, list_bytes)
                budget -= len(extra['landscapeList'].encode())
            budget -= sketch_bytes
        items, omitted = [], []
        for n, i in enumerate(selected[:16]):
            if budget <= 0:
                omitted.append(i)
                continue
            try:
                data = snapshots[i] if i in snapshots else read_bytes(root, i)
                if with_cards and i == action:
                    data = cards.aged(decoded(data), cards.now()).encode()
            except FileNotFoundError:
                omitted.append(i)
                continue
            share = max(1, budget // (min(len(selected), 16) - n))
            end = page_end(data, share)
            items.append({'id': i, 'text': decoded(data[:end]), 'omitted': end < len(data) or i == 'portrait' and more})
            budget -= end
        if sketch_bytes:
            items.extend(recent_sketches(root, sketch_bytes))
        return {'items': items, 'omittedIds': omitted + selected[16:80], **extra}


def recent_sketches(root, room):
    """The newest month's last whole lines that fit in room bytes; older lines are left out on purpose."""
    months = sorted(ids(root, 'month'))
    if not months:
        return []
    try:
        data = read_bytes(root, months[-1])
    except FileNotFoundError:
        return []
    start = max(0, len(data) - room)
    if start and data[start - 1] != 10:  # LF means the first line already fits.
        newline = data.find(b'\n', start)
        start = len(data) if newline == -1 else newline + 1
    return [{'id': months[-1], 'text': decoded(data[start:]), 'omitted': start > 0}]


SEARCH_HEADING = re.compile(r' {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\Z')
SEARCH_FENCE = re.compile(r' {0,3}(`{3,}|~{3,})(.*)\Z')


def matching_lines(root, term):
    for kind in ('portrait', 'stories', 'landscape', 'cards', 'month', 'history'):
        for identifier in sorted(ids(root, kind)):
            _, leaf = split_id(identifier)
            file = f'{FOLDERS[kind]}/{leaf}' if FOLDERS[kind] else leaf
            section, section_line, fence = None, None, None
            with folder(root, kind) as parent, store.fd_at(parent, leaf, os.O_RDONLY) as fd:
                initial = store.private_file(fd, LIMIT[kind])
                with os.fdopen(fd, 'rb', closefd=False) as stream:
                    count = 0
                    for number, raw in enumerate(stream, 1):
                        count += len(raw)
                        if count > LIMIT[kind]:
                            store.conflict('This document changed while searching.')
                        line = decoded(raw).rstrip('\r\n')
                        marker = SEARCH_FENCE.fullmatch(line)
                        if marker:
                            if fence is None:
                                fence = marker[1]
                            elif marker[1].startswith(fence) and not marker[2].strip():
                                fence = None
                        elif fence is None and (heading := SEARCH_HEADING.fullmatch(line)):
                            section, section_line = heading[1][:160], number
                        if match := term.search(line):
                            start = max(0, match.start() - (240 - len(match[0])) // 2)
                            end = min(len(line), start + 240)
                            if os.fstat(fd).st_ctime_ns != initial.st_ctime_ns:
                                store.conflict('This document changed while searching.')
                            yield {'id': identifier, 'file': file, 'line': number, 'section': section,
                                   'sectionLine': section_line, 'quote': line[start:end],
                                   'truncated': start > 0 or end < len(line)}
                if os.fstat(fd).st_ctime_ns != initial.st_ctime_ns:
                    store.conflict('This document changed while searching.')


def browse_search(a):
    query = text(a['query'], 160).strip()
    if '\n' in query or '\r' in query:
        invalid()
    # Hyphens and underscores are part of names/IDs. No query is a pattern.
    left = r'(?<![\w-])' if re.match(r'[\w-]', query[0]) else ''
    right = r'(?![\w-])' if re.match(r'[\w-]', query[-1]) else ''
    term = re.compile(left + re.escape(query) + right, re.I)
    cursor = integer(a.get('cursor', 0), 0, 2**53 - 1)

    with reading(a['path']) as root:
        matches = matching_lines(root, term)
        try:
            page = list(islice(matches, cursor, cursor + 13))
        finally:
            matches.close()
    return {'items': page[:12], 'nextCursor': cursor + 12 if len(page) > 12 else None,
            'status': 'matches' if page else 'end' if cursor else 'no_match'}


OPERATIONS = {'browse.list': browse_list, 'browse.read': browse_read, 'browse.create': browse_create,
              'browse.edit': browse_edit, 'browse.triggers': browse_edit, 'browse.search': browse_search,
              'portrait.setName': set_name, 'context.select': context_select, 'cards.before': cards_before}
REQUIRED = {'browse.list': {'path'}, 'browse.read': {'path', 'id'}, 'browse.create': {'path', 'kind', 'slug', 'title'},
            'browse.edit': {'path', 'id', 'baseHash', 'text'}, 'browse.triggers': {'path', 'id', 'baseHash', 'triggers'},
            'browse.search': {'path', 'query'}, 'portrait.setName': {'path', 'name'},
            'context.select': {'path', 'event'}, 'cards.before': {'path'}}
OPTIONAL = {'browse.list': {'kind', 'cursor'}, 'browse.read': {'cursor', 'query', 'section', 'ages', 'human'}, 'browse.edit': {'human'},
            'browse.create': {'triggers'},
            'browse.search': {'cursor'}, 'context.select': {'query', 'actionLandscape', 'budgetBytes', 'sketchBytes', 'cards',
                                                                       'listBytes', 'shortlist', 'conversation', 'counts', 'landscape'},
            'cards.before': {'before', 'command'}}
