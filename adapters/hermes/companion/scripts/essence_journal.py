"""Private, redo-free file transactions. Rename of the journal to an event is commit."""
from contextlib import contextmanager
import errno
import json
import os
import re
import stat
import uuid

from essence_platform import acl_grants, copy_policy, exchange, exclusive_rename
from essence_store import PENDING as JOURNAL, STATE, StoreError, check_owned, fd_at, new_file, unsafe
from essence_proposal import DIGEST, DOCUMENT, image
from essence_proposal_schema import MAX_PORTRAIT, compact, digest

EVENT = re.compile(r'event-[0-9]{16}\.json\Z')
HASH = re.compile(r'[0-9a-f]{64}\Z')
FILES = {'portrait': (DOCUMENT, MAX_PORTRAIT), 'digest': (DIGEST, 256)}
# Learning may also change landscapes: one file kind per landscape, in the landscapes folder.
LANDSCAPE = re.compile(r'landscape:([a-zA-Z0-9][a-zA-Z0-9_-]{0,119})\Z')
LANDSCAPES, MAX_LANDSCAPE = 'landscapes', 256_000
MAX_EVENT = 131072


def where(kind):
    """(folder or None for the store root, file name, size limit) of a journaled file kind."""
    if kind in FILES:
        return None, *FILES[kind]
    match = LANDSCAPE.fullmatch(kind) if isinstance(kind, str) else None
    if not match:
        unsafe()
    return LANDSCAPES, match[1] + '.md', MAX_LANDSCAPE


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
        check_owned(st)
        if st.st_dev != os.fstat(root).st_dev:
            unsafe()
        yield fd, name


def conflict():
    raise StoreError('conflict', 'Store contents changed. No newer edits will be overwritten.')


def check_private(st):
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        unsafe()


@contextmanager
def state(root, create):
    try:
        if create:
            try:
                os.mkdir(STATE, 0o700, dir_fd=root)
                os.fsync(root)
            except FileExistsError:
                pass
        handle = os.open(STATE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
    except FileNotFoundError:
        if create:
            raise
        yield None
        return
    except NotADirectoryError:
        unsafe()
    try:
        st = os.fstat(handle)
        check_private(st)
        if acl_grants(handle) or st.st_dev != os.fstat(root).st_dev:
            unsafe()
        yield handle
    finally:
        os.close(handle)


def private_read(db, name, limit, optional=False):
    try:
        with fd_at(db, name, os.O_RDONLY) as fd:
            st = os.fstat(fd)
            check_private(st)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:
                unsafe()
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
    with parent(root, kind) as (folder, name):
        return identity_at(folder, name, kind)


def check_roots(root, expected):
    for kind, version in expected.items():
        if live_identity(root, kind) != version:
            conflict()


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
                any(k not in FILES and not LANDSCAPE.fullmatch(k) for k in event['files']) or
                ('portrait' in event['files']) != ('digest' in event['files'])):
            unsafe()
        if ((event['kind'] != 'edit' and not re.fullmatch('[0-9a-f]{32}', event['proposalId'])) or
                (event['kind'] == 'edit' and ('proposalId' in event or event['files'].keys() != FILES.keys())) or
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
    new_file(db, held, raw)
    if expected is not None:
        with parent(root, kind) as (folder, name), fd_at(folder, name, os.O_RDONLY) as src, \
                fd_at(db, held, os.O_RDONLY) as dst:
            copy_policy(src, dst)
            os.fsync(dst)
    os.fsync(db)
    return identity_at(db, held, kind)


def swap(root, db, kind, held, live, parked):
    with parent(root, kind) as (folder, name):
        swap_in(folder, name, db, kind, held, live, parked)


def swap_in(root, name, db, kind, held, live, parked):
    """Never unlink or overwrite an inode. Exchange, or move exclusively to an empty slot."""
    if identity_at(root, name, kind) != live or identity_at(db, held, kind) != parked:
        conflict()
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
    if identity_at(root, name, kind) != parked or identity_at(db, held, kind) != live:
        conflict()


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


def check_displaced(db, event):
    for k, (before, _) in event['images'].items():
        if identity_at(db, slot(event, k), k) != before:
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


def commit(root, db, identity, names, event, files, expected=None):
    for k in files:
        if expected[k] is not None and not expected[k][4] & stat.S_IWUSR:
            unsafe()
    number = int(names[-1][6:-5])+1 if names else 1
    name = f'event-{number:016d}.json'
    expected = expected or {}
    check_roots(root, expected)
    pairs, images = {}, {}
    for k, (before, after) in files.items():
        pairs[k] = [blob(db, before), blob(db, after)]
        images[k] = [expected[k], stage(root, db, event, k, expected[k], after)]
        if expected[k] is not None and images[k][1] is not None and images[k][1][8] != expected[k][8]:
            conflict()
    event.update(version=1, store=identity, file=name, files=pairs, images=images)
    checksum = digest(compact(event).encode())
    raw = compact(dict(event, checksum=checksum)).encode()
    if len(raw) > MAX_EVENT:
        raise StoreError('invalid_request', 'The proposal is too large to record.')
    publish(db, JOURNAL, raw)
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
        recover(root, db, identity)
        raise
    os.fsync(db)
