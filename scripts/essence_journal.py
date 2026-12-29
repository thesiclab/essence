"""Private, redo-free file transactions. Rename of the journal to an event is commit."""
from contextlib import ExitStack, contextmanager
import errno
import json
import os
import re
import stat
import uuid

from essence_platform import exchange, exclusive_rename
from essence_store import PENDING as JOURNAL, STATE, StoreError, fd_at, mkdir_at, new_file, path_at, unsafe
from essence_proposal import DIGEST, DOCUMENT, image
from essence_proposal_schema import MAX_PORTRAIT, compact, digest

EVENT = re.compile(r'event-[0-9]{16}\.json\Z')
HASH = re.compile(r'[0-9a-f]{64}\Z')
# 'digest' is only for records of Essence 4.0.0 and earlier: reading them and restoring an interrupted one.
FILES = {'portrait': (DOCUMENT, MAX_PORTRAIT), 'digest': (DIGEST, 256)}
# Learning may also change landscapes, their cards and their history, and memory.save strokes and brushes:
# one file kind per file.
PLACED = re.compile(r'(landscape|cards|history|stroke|brush):([a-zA-Z0-9][a-zA-Z0-9_-]{0,119})\Z')
PLACES = {'landscape': ('landscapes', 256_000), 'cards': ('cards', 256_000), 'history': ('history', 4 * 1024 * 1024),
          'stroke': ('strokes', 128_000), 'brush': ('brushes', 128_000)}
SAVED = ('landscape', 'stroke', 'brush')  # What memory.save changes.
MAX_EVENT = 131072


def where(kind):
    """(folder or None for the store root, file name, size limit) of a journaled file kind."""
    if kind in FILES:
        return None, *FILES[kind]
    match = PLACED.fullmatch(kind) if isinstance(kind, str) else None
    if not match:
        unsafe()
    folder, limit = PLACES[match[1]]
    return folder, match[2] + '.md', limit


def may_be_absent(kind):
    """Kinds whose file may be absent before or after a transaction."""
    return kind == 'digest' or kind not in FILES


@contextmanager
def parent(root, kind):
    folder, name, _ = where(kind)
    if folder is None:
        yield root, name
        return
    with fd_at(root, folder, os.O_RDONLY | os.O_DIRECTORY) as fd:
        st = os.fstat(fd)
        if st.st_dev != os.fstat(root).st_dev:
            unsafe(folder, 'on a different filesystem from the store')
        yield fd, name


def conflict(message='Store contents changed. No newer edits will be overwritten.'):
    raise StoreError('conflict', message)


def policy_conflict():
    conflict('The access permissions of a file changed. Nothing was saved.')


def check_policy(seen, expected):
    """Refuse by name when the file and its bytes are the same and only the mode, owner or ACL differs."""
    if seen != expected and seen and expected and (seen[:4], seen[7]) == (expected[:4], expected[7]):
        policy_conflict()


def check_identity(seen, expected):
    check_policy(seen, expected)
    if seen != expected:
        conflict()


@contextmanager
def state(root, create):
    if create:
        try:
            mkdir_at(root, STATE)
            os.fsync(root)
        except FileExistsError:
            pass
    with ExitStack() as stack:
        try:
            handle = stack.enter_context(fd_at(root, STATE, os.O_RDONLY | os.O_DIRECTORY))
        except FileNotFoundError:
            if create:
                raise
            handle = None
        if handle is not None and os.fstat(handle).st_dev != os.fstat(root).st_dev:
            unsafe(STATE, 'on a different filesystem from the store')
        yield handle


def private_read(db, name, limit, optional=False):
    try:
        with fd_at(db, name, os.O_RDONLY) as fd:
            if os.fstat(fd).st_size > limit:
                unsafe(path_at(db, name), 'file exceeds the size limit')
            with os.fdopen(fd, 'rb', closefd=False) as f:
                raw = f.read(limit+1)
            if len(raw) > limit:
                unsafe()
            return raw
    except FileNotFoundError:
        if optional:
            return None
        unsafe()


def publish(db, name, raw):
    scratch = 'write-' + uuid.uuid4().hex
    new_file(db, scratch, raw)
    try:
        exclusive_rename(db, scratch, db, name)
    except FileExistsError:
        conflict()
    os.fsync(db)


def blob(db, raw):
    if raw is None:
        return None
    key = digest(raw)
    name = 'blob-' + key
    old = private_read(db, name, len(raw), optional=True)
    if old is None:
        publish(db, name, raw)
    elif old != raw:
        unsafe()
    return key


def load_blob(db, key, kind):
    if key is None and may_be_absent(kind):
        return None
    if not isinstance(key, str) or not HASH.fullmatch(key):
        unsafe()
    raw = private_read(db, 'blob-' + key, where(kind)[2])
    if digest(raw) != key:
        unsafe()
    return raw


def identity_at(folder, name, kind):
    return image(folder, name, where(kind)[2])[1]


def live_identity(root, kind):
    try:
        with parent(root, kind) as (folder, name):
            return identity_at(folder, name, kind)
    except FileNotFoundError:
        return None  # The folder itself is missing, for example because git keeps no empty folder.


def make_folder(root, kind):
    try:
        mkdir_at(root, where(kind)[0])
        os.fsync(root)
    except FileExistsError:
        pass


def check_roots(root, expected):
    for kind, version in expected.items():
        check_identity(live_identity(root, kind), version)


def edits_only(event):
    """An edit changes the portrait alone. A memory.save also names its document: that file, and for a landscape
    its cards and history."""
    files = event['files'].keys()
    if 'documentId' not in event:
        return files - {'digest'} == {'portrait'}
    document = event['documentId']
    kind, _, slug = document.partition(':')
    sides = {'cards:' + slug, 'history:' + slug} if kind == 'landscape' else set()
    return kind in SAVED and isinstance(event['reason'], str) and document in files and files <= {document} | sides


def read_event(db, name, identity, optional=False):
    raw = private_read(db, name, MAX_EVENT, optional)
    if raw is None:
        return None
    try:
        event = json.loads(raw)
        if not isinstance(event, dict) or event.pop('checksum', None) != digest(compact(event).encode()):
            unsafe()
        if name != JOURNAL and private_read(db, 'seal-'+name, 64) != digest(compact(event).encode()).encode():
            unsafe()
        if (type(event['version']) is not int or event['version'] != 1 or event['store'] != identity or
                not EVENT.fullmatch(event['file']) or (name != JOURNAL and event['file'] != name) or
                event['kind'] not in ('record', 'approve', 'reject', 'undo', 'edit') or
                not isinstance(event['files'], dict) or
                any(k not in FILES and not PLACED.fullmatch(k) for k in event['files']) or
                'digest' in event['files'] and 'portrait' not in event['files']):
            unsafe()
        if ((event['kind'] != 'edit' and not re.fullmatch('[0-9a-f]{32}', event['proposalId'])) or
                (event['kind'] == 'edit' and ('proposalId' in event or not edits_only(event))) or
                event['kind'] != 'record' and not re.fullmatch('[0-9a-f]{32}', event['transactionId']) or
                event['images'].keys() != event['files'].keys()):
            unsafe()
        for kind, images in event['images'].items():
            if len(images) != 2:
                unsafe()
            for ref, key in zip(images, event['files'][kind]):
                if ref is None:
                    if not may_be_absent(kind) or key is not None:
                        unsafe()
                elif (not isinstance(ref, list) or len(ref) != 9 or not all(type(v) is int for v in ref[:7])
                      or ref[7] != key or not HASH.fullmatch(key) or not HASH.fullmatch(ref[8])):
                    unsafe()
        for pair in event['files'].values():
            if not isinstance(pair, list) or len(pair) != 2:
                unsafe()
    except (TypeError, KeyError, ValueError, AttributeError, RecursionError):
        unsafe()
    return event


def slot(event, kind):
    return 'held-' + event['transactionId'] + '-' + kind


def stage(root, db, event, kind, expected, raw):
    if raw is None:
        return None
    held = slot(event, kind)
    # The copy already has its final mode and ACL, so a crash never leaves another policy on the
    # live file. Until the exchange, the owner-only state folder keeps everyone else out.
    if expected is None and 'undoOf' in event:
        # A removed file comes back with the mode and ACL of the original, which the journal kept.
        with fd_at(db, slot(dict(event, transactionId=event['undoOf']), kind), os.O_RDONLY) as src:
            new_file(db, held, raw, src)
    elif expected is None:
        new_file(db, held, raw)
    else:
        with parent(root, kind) as (folder, name), fd_at(folder, name, os.O_RDONLY) as src:
            new_file(db, held, raw, src)
    os.fsync(db)
    return identity_at(db, held, kind)


def swap(root, db, kind, held, live, parked):
    with parent(root, kind) as (folder, name):
        swap_in(folder, name, db, kind, held, live, parked)


def swap_in(root, name, db, kind, held, live, parked):
    """Never unlink or overwrite an inode. Exchange, or move exclusively to an empty slot."""
    check_identity(identity_at(root, name, kind), live)
    check_identity(identity_at(db, held, kind), parked)
    try:
        if live is None:
            exclusive_rename(db, held, root, name)
        elif parked is None:
            exclusive_rename(root, name, db, held)
        else:
            exchange(root, name, db, held)
    except (FileNotFoundError, FileExistsError):
        conflict()
    except OSError as e:
        if e.errno in (errno.ENOSYS, errno.ENOTSUP, errno.EINVAL):
            raise StoreError('unavailable', 'This store requires atomic file exchange and no-replace rename.') from None
        raise
    os.fsync(root)
    os.fsync(db)
    check_identity(identity_at(root, name, kind), parked)
    check_identity(identity_at(db, held, kind), live)


def move(root, db, event, rollback):
    for kind, (before, after) in event['images'].items():
        held = slot(event, kind)
        if not rollback:
            swap(root, db, kind, held, before, after)
            continue
        live = live_identity(root, kind)
        parked = identity_at(db, held, kind)
        if parked == after:
            # Not exchanged, or already restored. An unrelated live edit stays put.
            continue
        if live != after:
            conflict()  # Never exchange an externally edited published image back.
        if parked is None and before is not None or parked is not None and before is None:
            conflict()
        # A racing save displaced by our exchange is the one to restore, not an older blob.
        swap(root, db, kind, held, live, parked)


def content(identity):
    """The content hash of a file identity, or None for an absent file."""
    return identity and identity[7]


def check_displaced(db, event, committed=False):
    """A committed event compares content only: copying or restoring a store gives its files new inodes and times."""
    for k, (before, _) in event['images'].items():
        seen = identity_at(db, slot(event, k), k)
        if (content(seen) != content(before)) if committed else (seen != before):
            raise StoreError('conflict', 'A displaced file changed. Both versions are retained in the store.')


def recover(root, db, identity):
    if db is None:
        return False
    event = read_event(db, JOURNAL, identity, optional=True)
    if event is None:
        return False
    published = private_read(db, event['file'], MAX_EVENT, optional=True)
    if published is not None and published == compact(dict(event, checksum=digest(compact(event).encode()))).encode():
        # A backup replayed a genuine intent after its commit. Never reverse a sealed decision.
        read_event(db, event['file'], identity)
        os.unlink(JOURNAL, dir_fd=db)
        os.fsync(db)
        return True
    if event['files'] and event['kind'] not in ('approve', 'undo', 'edit'):
        unsafe()
    move(root, db, event, rollback=True)
    marker = 'seal-' + event['file']
    seal = private_read(db, marker, 64, optional=True)
    if seal is not None:
        if seal != digest(compact(event).encode()).encode():
            unsafe()
        os.unlink(marker, dir_fd=db)
        os.fsync(db)
    os.unlink(JOURNAL, dir_fd=db)
    os.fsync(db)
    return True


def event_names(db):
    if db is None:
        return []
    with os.scandir(db) as entries:
        names, seals = [], set()
        for item in entries:
            if EVENT.fullmatch(item.name):
                names.append(item.name)
            elif item.name.startswith('seal-event-'):
                seals.add(item.name[5:])
    names.sort()
    if seals != set(names) or any(int(n[6:-5]) != i for i, n in enumerate(names, 1)):
        unsafe()
    return names


def all_staged(db, event):
    """True while every slot still holds its staged copy, so nothing was exchanged."""
    try:
        return all(identity_at(db, slot(event, k), k) == after for k, (_, after) in event['images'].items())
    except (OSError, StoreError):
        return False


def discard(db, event, kinds):
    """Drop the staged copies of a refused transaction that exchanged nothing."""
    for kind in kinds:
        try:
            os.unlink(slot(event, kind), dir_fd=db)
        except FileNotFoundError:
            pass
    os.fsync(db)


def commit(root, db, identity, names, event, files, expected=None):
    for k in files:
        if expected[k] is not None and not expected[k][4] & stat.S_IWUSR:
            folder, leaf, _ = where(k)
            unsafe(os.path.join(folder, leaf) if folder else leaf, 'owner is not allowed to write')
    number = int(names[-1][6:-5])+1 if names else 1
    name = f'event-{number:016d}.json'
    expected = expected or {}
    check_roots(root, expected)
    pairs, images = {}, {}
    try:
        for k, (before, after) in files.items():
            pairs[k] = [blob(db, before), blob(db, after)]
            images[k] = [expected[k], stage(root, db, event, k, expected[k], after)]
            if expected[k] is not None and images[k][1] is not None and images[k][1][8] != expected[k][8]:
                policy_conflict()
        event.update(version=1, store=identity, file=name, files=pairs, images=images)
        checksum = digest(compact(event).encode())
        raw = compact(dict(event, checksum=checksum)).encode()
        if len(raw) > MAX_EVENT:
            raise StoreError('invalid_request', 'The proposal is too large to record.')
        publish(db, JOURNAL, raw)
    except (OSError, StoreError):
        # A publish that failed after its rename left a journal. Recovery then needs the copies.
        if JOURNAL not in os.listdir(db):
            discard(db, event, files)
        raise
    try:
        # Both complete images and all intended hashes are durable before the first rename.
        check_roots(root, expected)
        move(root, db, event, rollback=False)
        publish(db, 'seal-'+name, checksum.encode())
        check_displaced(db, event)
        check_roots(root, {k: images[k][1] if k in images else v for k, v in expected.items()})
        try:
            exclusive_rename(db, JOURNAL, db, name)
        except FileExistsError:
            conflict()
    except (OSError, StoreError):
        unused = all_staged(db, event)
        recover(root, db, identity)
        if unused:
            discard(db, event, files)
        raise
    os.fsync(db)
