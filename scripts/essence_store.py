"""Package-local native store operations. Paths and journal bytes are untrusted."""
from contextlib import contextmanager
from contextvars import ContextVar
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import uuid

from essence_platform import acl_grants, copy_policy, exclusive_rename

try:
    import fcntl
except ImportError:
    fcntl = None

META = '.essence-store.json'
INIT = '.essence-creating'
JOURNAL = '.essence-migration'
STAGE = re.compile(r'(apply|undo)-([0-9a-f]{32})-([0-9a-f]{64})\Z')
MONTH = re.compile(r'[0-9]{4}-(?:0[1-9]|1[0-2])(?:-[0-9]{2})?\.md\Z')
LIMIT_FILES, LIMIT_BYTES = 32768, 256 * 1024 * 1024
# The starter Identity. Replace this one file to change what a new store starts with.
TEMPLATE = Path(__file__).resolve().parent.parent / 'templates' / 'portrait.md'


class StoreError(Exception):
    def __init__(self, code, message, new_hosts=()):
        super().__init__(message)
        self.code = code
        self.new_hosts = new_hosts  # Only memory.save sets it: the web hosts the person can say yes to.


def unsafe(path=None, reason=None):
    message = (f'{display(path)}: {reason}.' if path is not None else
               'Choose a safe, locally owned store without external links or special files.')
    raise StoreError('unsafe_store', message)


def display(path):
    return ''.join(c if c.isprintable() else ascii(c)[1:-1] for c in path)


repairs = ContextVar('repairs', default=None)
_mkdir_lock = threading.Lock()


def conflict(message='Store changed since migration.'):
    raise StoreError('conflict', message)


def runtime():
    if (not fcntl or not hasattr(fcntl, 'flock') or not hasattr(os, 'O_NOFOLLOW') or
            not hasattr(os, 'O_DIRECTORY') or not hasattr(os, 'getuid') or
            not {os.open, os.stat, os.mkdir, os.rmdir, os.readlink, os.unlink, os.rename} <= os.supports_dir_fd or
            os.scandir not in os.supports_fd or os.stat not in os.supports_follow_symlinks):
        raise StoreError('unavailable', 'Use Python 3 on a system with directory-relative file access and advisory locks.')


def parts(path):
    if (not isinstance(path, str) or not path.startswith('/') or '\x00' in path or
            any(0xd800 <= ord(c) <= 0xdfff for c in path)):
        raise StoreError('invalid_request', 'Select an absolute store path.')
    names = path[1:].split('/')
    if any(s in ('', '.', '..') for s in names):
        raise StoreError('invalid_request', 'Select a canonical absolute store path.')
    return names


class DirectoryFD(int):
    def __new__(cls, fd, path):
        self = super().__new__(cls, fd)
        self.path = path
        return self


def path_at(parent, name):
    return os.path.join(getattr(parent, 'path', ''), name)


def check_entry(st, path, directory=False, ancestor=False):
    if stat.S_ISLNK(st.st_mode):
        unsafe(path, 'symbolic link')
    if st.st_uid != os.getuid() and not (ancestor and st.st_uid == 0):
        unsafe(path, 'owned by another user')
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            unsafe(path, 'special file')
        unsafe(path, 'not a directory' if directory else 'not a regular file')
    if not directory:
        if st.st_nlink != 1:
            unsafe(path, 'hardlinked file')


def check_acl(fd, path, *, ancestor=False):
    if acl_grants(fd, ancestor=ancestor):
        unsafe(path, 'ACL grants write or other unsafe access to others')


def check_fd(fd, path, *, directory=False, private=False, repair=True, before=None):
    st = os.fstat(fd)
    check_entry(st, path, directory)
    if before is not None and not os.path.samestat(before, st):
        conflict(f'{display(path)} changed while opening the store.')
    check_acl(fd, path)
    mode = stat.S_IMODE(st.st_mode)
    if private and not directory and mode & 0o011:
        unsafe(path, 'executable by group or others')
    remove = mode & (0o077 if private and directory else 0o066 if private else 0o022)
    if remove and repair:
        os.fchmod(fd, mode & ~remove)
        notices = repairs.get()
        if notices is not None:
            reasons = [label for bits, label in ((0o020, 'group-writable'), (0o002, 'other-writable'),
                       (0o040, 'group-readable'), (0o004, 'other-readable'),
                       (0o010, 'group-searchable'), (0o001, 'other-searchable')) if remove & bits]
            notices.setdefault(path, f'fixed: {display(path)} was {" and ".join(reasons)}')
    return st


def private_path(path):
    folder, name = os.path.split(path)
    if folder == 'sketchbook':
        return name == '.lock' or MONTH.fullmatch(name) is not None
    if folder == STATE:
        # Displaced originals retain their identity for rollback.
        return not name.startswith(('held-', 'previous-landscape-'))
    return folder == JOURNAL or path in (META, 'synthesis-inbox.md', '.essence-check-switches.json', 'scrapbook.jsonl')


@contextmanager
def fd_at(parent, name, flags, *, repair=True):
    path = path_at(parent, name)
    directory = bool(flags & os.O_DIRECTORY)
    flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    created = False
    before = None
    # O_EXCL identifies a newly created inode even under a restrictive umask.
    if flags & os.O_CREAT:
        try:
            fd = os.open(name, flags | os.O_EXCL, 0o600, dir_fd=parent)
            created = True
        except FileExistsError:
            if flags & os.O_EXCL:
                raise
            flags &= ~os.O_CREAT
    if not created:
        before = os.stat(name, dir_fd=parent, follow_symlinks=False)
        check_entry(before, path, directory)
        try:
            fd = os.open(name, flags, dir_fd=parent)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EISDIR):
                check_entry(os.stat(name, dir_fd=parent, follow_symlinks=False), path, directory)
                conflict(f'{display(path)} changed while opening the store.')
            raise
    try:
        private = path in (STATE, JOURNAL) if directory else private_path(path)
        check_fd(fd, path, directory=directory, private=private, repair=repair, before=before)
        if created:
            os.fchmod(fd, 0o600)
        yield DirectoryFD(fd, path) if directory else fd
    finally:
        os.close(fd)


def mkdir_at(parent, name):
    # mkdir has no fd-returning form. Keep the owner bits even under a
    # restrictive caller umask so we can open and chmod the new directory.
    with _mkdir_lock:
        old = os.umask(0o077)
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        finally:
            os.umask(old)
    with fd_at(parent, name, os.O_RDONLY | os.O_DIRECTORY) as fd:
        os.fchmod(fd, 0o700)


@contextmanager
def directory(names):
    path = '/'
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for i, name in enumerate(names):
            st = os.fstat(fd)
            check_entry(st, path, directory=True, ancestor=True)
            if st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX:
                unsafe(path, 'ancestor is writable by group or others')
            check_acl(fd, path, ancestor=True)
            path = os.path.join(path, name)
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
            check_entry(before, path, directory=True, ancestor=i < len(names) - 1)
            try:
                new = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    unsafe(path, 'symbolic link or not a directory')
                raise
            if not os.path.samestat(before, os.fstat(new)):
                os.close(new)
                conflict(f'{display(path)} changed while opening the store.')
            os.close(fd)
            fd = new
        yield fd
    finally:
        os.close(fd)


@contextmanager
def lock(fd, exclusive):
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except BlockingIOError:
        conflict('Store is busy. Try again when the current operation finishes.')
    try:
        yield fd
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)


STATE = '.essence-state'
PENDING = 'pending.json'


def check_interrupted(root):
    try:
        with fd_at(root, STATE, os.O_RDONLY | os.O_DIRECTORY, repair=False) as state:
            with fd_at(state, PENDING, os.O_RDONLY, repair=False):
                pass
    except FileNotFoundError:
        return
    conflict('A document transaction was interrupted. Use proposal.recover before reading this store.')


@contextmanager
def open_store(path, exclusive=False, allow_interrupted=False):
    runtime()
    with directory(parts(path)) as fd:
        # The root is the first directory eligible for repair. Check its ACL
        # before touching the marker, and leave future formats alone.
        with lock(fd, exclusive):
            root = DirectoryFD(fd, '')
            st = check_fd(root, path, directory=True, repair=False)
            if st.st_mode & 0o022:
                read_meta(root, repair=False)
                check_fd(root, path, directory=True)
            if not allow_interrupted:
                check_interrupted(root)
            yield root


def private_file(fd, limit):
    st = os.fstat(fd)
    if st.st_size > limit:
        unsafe()
    return st


def read_at(root, name, limit):
    with fd_at(root, name, os.O_RDONLY) as fd:
        private_file(fd, limit)
        with os.fdopen(fd, 'rb', closefd=False) as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            unsafe()
        return data


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        unsafe()
    return obj


def read_meta(root, *, repair=True):
    try:
        with fd_at(root, META, os.O_RDONLY, repair=False) as fd:
            private_file(fd, 4096)
            raw = os.read(fd, 4097)
            try:
                meta = json.loads(raw.decode('utf8'), object_pairs_hook=unique_fields)
            except (ValueError, RecursionError):
                unsafe(META, 'invalid store marker')
            if len(raw) > 4096 or not isinstance(meta, dict) or type(meta.get('format')) is not int:
                unsafe(META, 'invalid store marker')
            if meta['format'] != 1:
                raise StoreError('unsupported_format', 'This engine cannot read this store format.')
            if not isinstance(meta.get('storeId'), str) or not re.fullmatch('[0-9a-f]{32}', meta['storeId']):
                unsafe(META, 'invalid store identity')
            if 'migration' in meta:
                old = meta['migration']
                if (not isinstance(old, dict) or old.get('id') != meta['storeId'] or
                        'before' not in old or old['before'] is not None or
                        not isinstance(old.get('documentsHash'), str) or
                        not re.fullmatch('[0-9a-f]{64}', old['documentsHash'])):
                    unsafe(META, 'invalid migration record')
            elif meta.get('scope') not in ('work', 'personal'):
                unsafe(META, 'invalid store scope')
            if repair:
                check_fd(fd, META, private=True)
            return meta
    except FileNotFoundError:
        return None


def names_at(root):
    with os.scandir(root) as entries:
        names = []
        for entry in entries:
            if len(names) >= LIMIT_FILES:
                unsafe()
            names.append(entry.name)
    return sorted(names)


@contextmanager
def workdir(root, create=False):
    if create:
        try:
            mkdir_at(root, JOURNAL)
        except FileExistsError:
            pass
        os.fsync(root)
    with fd_at(root, JOURNAL, os.O_RDONLY | os.O_DIRECTORY) as work:
        yield work


def journal(work):
    entries = names_at(work)
    if not entries:
        return None
    if len(entries) != 1 or not STAGE.fullmatch(entries[0]):
        unsafe(JOURNAL, 'unexpected migration journal entries')
    with fd_at(work, entries[0], os.O_RDONLY):
        return entries[0]


def pending(root, names):
    if JOURNAL in names:
        with workdir(root) as work:
            stage = journal(work)
            if stage:
                op = 'undoMigration' if stage.startswith('undo-') else 'migrate'
                conflict(f'Store transition was interrupted. Resume store.{op}.')


def current_month(book, path, st):
    rel = 'sketchbook/current.md'
    if not stat.S_ISLNK(st.st_mode):
        unsafe(rel, 'expected the legacy month link')
    if st.st_uid != os.getuid():
        unsafe(rel, 'owned by another user')
    if st.st_nlink != 1:
        unsafe(rel, 'hardlinked symbolic link')
    target = os.readlink('current.md', dir_fd=book)
    leaf = target.removeprefix(path + '/sketchbook/') if path else target
    if not MONTH.fullmatch(leaf):
        unsafe(rel, 'symbolic link points outside the monthly sketches')
    try:
        with fd_at(book, leaf, os.O_RDONLY) as fd:
            private_file(fd, LIMIT_BYTES)
    except FileNotFoundError:
        unsafe(rel, 'symbolic link points to a missing month')
    return target, leaf


def hash_entry(h, rel, mode):
    # Field lengths and type tags separate names, content hashes and links.
    key = os.fsencode(rel)
    h.update(len(key).to_bytes(4, 'big') + key)
    h.update(stat.S_IMODE(mode).to_bytes(2, 'big'))


def inventory(root, digest=False, path=None, skip=None):
    """Check the tree, hashing bytes only for migration or undo."""
    docs = {'portrait': 0, 'landscapes': 0, 'months': 0}
    h = hashlib.sha256() if digest else None
    count = size = 0

    def walk(fd, prefix='', depth=0):
        nonlocal count, size
        if depth > 32:
            unsafe()
        for name in names_at(fd):
            if not prefix and name in (META, JOURNAL, skip):
                continue
            count += 1
            if count > LIMIT_FILES:
                unsafe()
            rel = prefix + name
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode):
                if rel != 'sketchbook/current.md':
                    unsafe(rel, 'symbolic link')
                target, _ = current_month(fd, path, st)
                if h:
                    hash_entry(h, rel, st.st_mode)
                    h.update(b'L' + hashlib.sha256(os.fsencode(target)).digest())
                continue
            if stat.S_ISDIR(st.st_mode):
                with fd_at(fd, name, os.O_RDONLY | os.O_DIRECTORY) as sub:
                    if h:
                        hash_entry(h, rel, os.fstat(sub).st_mode)
                        h.update(b'D')
                    walk(sub, rel + '/', depth + 1)
                continue
            if rel == 'portrait.md':
                docs['portrait'] = 1
            elif prefix == 'landscapes/' and name.endswith('.md') and name != 'INDEX.md':
                docs['landscapes'] += 1
            elif prefix == 'sketchbook/' and MONTH.fullmatch(name):
                docs['months'] += 1
            with fd_at(fd, name, os.O_RDONLY) as src:
                if h:
                    before = private_file(src, LIMIT_BYTES - size)
                    hash_entry(h, rel, before.st_mode)
                    file_hash = hashlib.sha256()
                    while True:
                        buf = os.read(src, 65536)
                        if not buf:
                            break
                        size += len(buf)
                        if size > LIMIT_BYTES:
                            unsafe(rel, 'file exceeds the store size limit')
                        file_hash.update(buf)
                    after = os.fstat(src)
                    if (before.st_ctime_ns, before.st_size) != (after.st_ctime_ns, after.st_size):
                        conflict('Store changed while it was being read.')
                    h.update(b'F' + file_hash.digest())
    walk(root)
    return docs, h.hexdigest() if h else None


def result(kind, docs):
    return dict(kind=kind, format={'native': 1, 'legacy': 0}.get(kind), writable=kind == 'native',
                migrationRequired=kind == 'legacy', documents=docs)


def inspect_fd(root, path=None):
    meta = read_meta(root)
    names = names_at(root)
    if INIT in names:
        with fd_at(root, INIT, os.O_RDONLY | os.O_DIRECTORY):
            conflict('Creation was interrupted. Choose a new destination and keep this directory for inspection.')
    pending(root, names)
    # History has an independent lifetime and must not consume the document inventory quota.
    if meta and STATE in names:
        with fd_at(root, STATE, os.O_RDONLY | os.O_DIRECTORY) as state, os.scandir(state) as entries:
            for entry in entries:
                with fd_at(state, entry.name, os.O_RDONLY):
                    pass
    docs, _ = inventory(root, skip=STATE if meta else None, path=path)
    if not docs['portrait']:
        if not names:
            return result('empty', docs)
        raise StoreError('not_store', 'The selected directory has no Essence portrait.')
    info = result('native' if meta else 'legacy', docs)
    if meta and 'migration' in meta:
        # If a caller lost its reply after the rename, it can still undo.
        info['migrationId'] = meta['storeId']
    return info


def require_native(root):
    meta = read_meta(root)
    if not meta:
        raise StoreError('not_store', 'An initialized native store is required.')
    names = names_at(root)
    if INIT in names:
        with fd_at(root, INIT, os.O_RDONLY | os.O_DIRECTORY, repair=False):
            pass
        conflict('Store initialization is incomplete.')
    pending(root, names)
    return meta


def inspect(args):
    try:
        with open_store(args['path']) as root:
            try:
                return inspect_fd(root, args['path'])
            except FileNotFoundError:
                conflict('Store changed while it was being inspected.')
    except FileNotFoundError:
        return result('missing', {'portrait': 0, 'landscapes': 0, 'months': 0})


def encode(meta):
    return json.dumps(meta, sort_keys=True, separators=(',', ':')).encode('ascii') + b'\n'


def write_bytes(fd, data):
    with os.fdopen(fd, 'wb', closefd=False) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(fd)


def new_file(root, name, data, original=None):
    """Owner-only, or with the access policy of the open original, set before any content."""
    with fd_at(root, name, os.O_WRONLY | os.O_CREAT | os.O_EXCL) as fd:
        if original is not None:
            copy_policy(original, fd)
        write_bytes(fd, data)


def create(args):
    runtime()
    names = parts(args['path'])
    scope = args['scope']
    if scope not in ('work', 'personal'):
        raise StoreError('invalid_request', 'Choose work or personal scope.')
    template = TEMPLATE.read_bytes()
    with directory(names[:-1]) as parent:
        parent_path = '/' + '/'.join(names[:-1])
        st = os.fstat(parent)
        check_entry(st, parent_path, directory=True)
        if st.st_mode & 0o022:
            unsafe(parent_path, 'ancestor is writable by group or others')
        check_acl(parent, parent_path)
        os.fsync(parent)
        try:
            mkdir_at(parent, names[-1])
        except FileExistsError:
            conflict('Destination exists. Choose a new store path.')
        with fd_at(parent, names[-1], os.O_RDONLY | os.O_DIRECTORY) as fd, lock(fd, True):
            root = DirectoryFD(fd, '')
            mkdir_at(root, INIT)
            os.fsync(root)
            new_file(root, 'portrait.md', template)
            for folder in ('landscapes', 'strokes', 'brushes', 'sketchbook'):
                mkdir_at(root, folder)
            new_file(root, META, encode({'format': 1, 'storeId': uuid.uuid4().hex, 'scope': scope}))
            os.fsync(root)
            os.rmdir(INIT, dir_fd=root)
            os.fsync(root)
            os.fsync(parent)
            return result('native', {'portrait': 1, 'landscapes': 0, 'months': 0})


def migration_meta(identity, digest):
    return {'format': 1, 'storeId': identity, 'migration': {'id': identity, 'before': None, 'documentsHash': digest}}


def migrate(args):
    if type(args['fromFormat']) is not int or args['fromFormat'] != 0:
        raise StoreError('unsupported_format', 'Only legacy format 0 can be migrated.')
    with open_store(args['path'], exclusive=True) as root:
        meta = read_meta(root)  # Check future formats before touching any state.
        names = names_at(root)
        if meta or INIT in names:
            conflict('Store is not a legacy migration candidate.')
        if STATE in names:
            conflict('This legacy store already uses the native transaction directory name.')
        os.fsync(root)
        docs, digest = inventory(root, digest=True, path=args['path'])
        if not docs['portrait']:
            raise StoreError('not_store', 'The selected directory has no Essence portrait.')
        with workdir(root, create=True) as work:
            stage = journal(work)
            if stage:
                action, identity, previous = STAGE.fullmatch(stage).groups()
                if action != 'apply' or previous != digest:
                    conflict('Store changed during migration. Preserve the journal and review the changes.')
            else:
                identity = uuid.uuid4().hex
            record = encode(migration_meta(identity, digest))
            if not stage:
                stage = f'apply-{identity}-{digest}'
                new_file(work, stage, record)
            else:
                with fd_at(work, stage, os.O_RDWR) as fd:
                    private_file(fd, len(record))
                    prefix = os.read(fd, len(record) + 1)
                    if not record.startswith(prefix):
                        unsafe(path_at(work, stage), 'invalid migration record')
                    os.fchmod(fd, 0o600)
                    write_bytes(fd, record[len(prefix):])
            os.fsync(work)
            try:
                exclusive_rename(work, stage, root, META)
            except FileExistsError:
                conflict('A format marker appeared. Both records were preserved.')
            os.fsync(root)
            os.fsync(work)
        return dict(result('native', docs), migrationId=identity)


def undo(args):
    with open_store(args['path'], exclusive=True) as root:
        meta = read_meta(root)
        identity = args['migrationId']
        if not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{32}', identity):
            conflict('This migration does not belong to the selected store.')
        if meta and meta.get('migration', {}).get('id') != identity:
            conflict('This migration does not belong to the selected store.')
        os.fsync(root)
        docs, digest = inventory(root, digest=True, path=args['path'])
        expected = encode(migration_meta(identity, digest))
        if meta and encode(meta) != expected:
            conflict()
        if JOURNAL not in names_at(root) and not meta:
            conflict('No migration is available to undo.')
        with workdir(root, create=bool(meta)) as work:
            stage = journal(work)
            if stage:
                action, old_id, old_digest = STAGE.fullmatch(stage).groups()
                if action != 'undo' or old_id != identity or meta:
                    conflict('A different transition or marker is present. Both records were preserved.')
            else:
                if not meta:
                    conflict('No migration is available to undo.')
                stage = f'undo-{identity}-{digest}'
                # Claim the actual marker before checking its bytes. Never unlink
                # the public pathname after validating an earlier lookup of it.
                exclusive_rename(root, META, work, stage)
                os.fsync(work)
                os.fsync(root)
            try:
                captured = read_at(work, stage, len(expected))
                matches = captured == expected
            except StoreError:
                captured, matches = None, False
            if not matches:
                if not meta and captured != encode(migration_meta(identity, old_digest)):
                    conflict('The interrupted undo record is unrecognized. Its bytes were preserved.')
                try:
                    exclusive_rename(work, stage, root, META)
                except FileExistsError:
                    conflict('A different marker is present. Both records were preserved.')
                os.fsync(root)
                os.fsync(work)
                conflict()
            os.unlink(stage, dir_fd=work)
            os.fsync(work)
        return result('legacy', docs)
