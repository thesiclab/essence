"""Read-only synthesis preparation and validation on a native store snapshot."""
import os
from contextlib import contextmanager

from essence_platform import policy_hash
from essence_store import StoreError, fd_at, open_store, private_file, require_native, unsafe
import essence_learning as learning
import essence_proposal_schema as schema

COMMON = ('path', 'source', 'model')
OPTIONAL = ('targets', 'schemaVersion')
DIGEST = 'portrait.md.sha256'
DOCUMENT = 'portrait.md'


@contextmanager
def errors():
    try:
        yield
    except schema.Invalid:
        raise StoreError('invalid_request', 'Invalid synthesis request or proposal.') from None
    except schema.InvalidPortrait:
        raise StoreError('unsafe_store', 'The portrait has an unsupported structure.') from None
    except learning.Refused as refused:
        raise StoreError('refused', f'The proposal was refused: {refused.reason}.') from None


def image(parent, name, limit):
    """Read bytes and identity on one pinned descriptor; absence is an explicit precondition."""
    try:
        with fd_at(parent, name, os.O_RDONLY) as fd:
            st = private_file(fd, limit)
            with os.fdopen(fd, 'rb', closefd=False) as f:
                data = f.read(limit+1)
            if len(data) > limit:
                unsafe()
            policy = policy_hash(fd)
            if os.fstat(fd).st_ctime_ns != st.st_ctime_ns or len(data) != st.st_size:
                raise StoreError('conflict', 'The file changed while it was being read.')
            return data, [st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, st.st_mode,
                          st.st_uid, st.st_gid, schema.digest(data), policy]
    except FileNotFoundError:
        return None, None


def version(args):
    value = args.get('schemaVersion', 1)
    schema.require(type(value) is int and value in (1, learning.VERSION))
    return value


def selected(args):
    return learning.selected(args) if version(args) == learning.VERSION else schema.selected(args)


def landscapes(fd, targets):
    """Texts and file identities of the selected landscapes, and every existing landscape slug."""
    import essence_content as content
    existing = sorted(i[10:] for i in content.ids(fd, 'landscape'))
    texts, identities = {}, {}
    wanted = [d for d, _ in targets if d.startswith('landscape:') and d != learning.NEW]
    if wanted:
        with content.folder(fd, 'landscape') as folder:
            for document in wanted:
                raw, identity = image(folder, document[10:] + '.md', learning.MAX_LANDSCAPE)
                if raw is None:
                    raise StoreError('conflict', 'A selected landscape no longer exists.')
                try:
                    texts[document[10:]] = raw.decode('utf-8')
                except UnicodeError:
                    raise schema.Invalid() from None
                identities[document] = identity
    return texts, identities, existing


def known_texts(fd):
    """Every document a planted web address could hide behind: portrait, landscapes, strokes, brushes."""
    import essence_content as content
    texts = []
    for kind in ('portrait', 'landscape', 'stroke', 'brush'):
        for identifier in content.ids(fd, kind):
            texts.append(content.read_bytes(fd, identifier).decode('utf-8', 'replace'))
    return texts


def base(fd, args, targets):
    meta = require_native(fd)
    raw, portrait_id = image(fd, DOCUMENT, schema.MAX_PORTRAIT)
    if raw is None:
        unsafe()
    stamp, digest_id = image(fd, DIGEST, 256)
    st = os.fstat(fd)
    identity = [meta['storeId'], st.st_dev, st.st_ino]
    if version(args) == learning.VERSION:
        texts, extra, existing = landscapes(fd, targets)
        snapshot = learning.Snapshot(raw, identity, args, targets, texts, existing)
    else:
        extra = {}
        snapshot = schema.Snapshot(raw, identity, args, targets)
    snapshot.identities = {'portrait': portrait_id, 'digest': digest_id, **extra}
    snapshot.stamp = stamp
    if stamp is not None and stamp.rstrip(b'\n') not in (
            snapshot.base.encode(), (snapshot.base + '  portrait.md').encode(),
            (snapshot.base + ' *portrait.md').encode()):
        raise StoreError('conflict', 'The portrait does not match its recorded digest.')
    return snapshot


def bound(fd, args):
    snapshot = base(fd, args, selected(args))
    token = args['snapshotId']
    schema.require(isinstance(token, str) and len(token) == 64 and all(c in '0123456789abcdef' for c in token))
    snapshot.bind(token[:32])
    if snapshot.id != args['snapshotId']:
        raise StoreError('conflict', 'The proposal no longer matches its source or store snapshot.')
    return snapshot


def validated(fd, args):
    snapshot = bound(fd, args)
    edits = schema.parse_output(args['output'], snapshot)
    return snapshot, edits, snapshot.render(edits)


def validated_v2(fd, args):
    """Snapshot, rendered outcome, checked suggestions and the store texts used as known hosts."""
    snapshot = bound(fd, args)
    edits, suggestions = learning.parse_output(args['output'], snapshot)
    known = known_texts(fd)
    outcome = learning.render(snapshot, edits, known)
    import essence_landscapes as landscapes_check
    touched = [d for d in outcome.changes if d != 'portrait']
    checker = landscapes_check.Store(fd)
    checker.cache.update({d: after for d, (_, after) in outcome.changes.items() if d != 'portrait'})
    outcome.warnings = checker.check(touched)
    return snapshot, outcome, suggestions, known


def prepare(args):
    with errors():
        schema.fields(args, (*COMMON, 'messages'), (*OPTIONAL, 'includeTargetText'))
        schema.check_messages(args['messages'])
        targets = selected(args)
        compact = 'includeTargetText' in args
        if compact:
            schema.require(args['includeTargetText'] is False and version(args) == learning.VERSION
                           and len(targets) == 1 and targets[0][0] not in ('portrait', learning.NEW))
        with open_store(args['path'], exclusive=False) as fd:
            snapshot = base(fd, args, targets)
            return snapshot.payload(args['messages'], False) if compact else snapshot.payload(args['messages'])


def validate(args):
    with errors():
        schema.fields(args, (*COMMON, 'snapshotId', 'output'), OPTIONAL)
        with open_store(args['path'], exclusive=False) as fd:
            if version(args) == learning.VERSION:
                _, outcome, suggestions, _ = validated_v2(fd, args)
                return {'edits': outcome.applied, 'skipped': outcome.skipped, 'warnings': outcome.warnings,
                        'suggestions': len(suggestions)}
            _, edits, _ = validated(fd, args)
            return {'edits': edits}


OPERATIONS = {'proposal.prepare': prepare, 'proposal.validate': validate}
# Grammar 2 adds landscapes and surgical edits; requests without schemaVersion 2 keep grammar 1.
CAPABILITIES = {'synthesis': 2, 'landscapeAppend': 1}
