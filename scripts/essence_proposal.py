"""Read-only synthesis preparation and validation on a native store snapshot. Learning never changes the portrait."""
import os
from contextlib import contextmanager

from essence_platform import policy_hash
from essence_store import StoreError, fd_at, open_store, private_file, require_native, unsafe
import essence_facts as facts
import essence_learning as learning
import essence_proposal_schema as schema

COMMON = ('path', 'source', 'model')
OPTIONAL = ('targets', 'schemaVersion', 'facts', 'cards', 'actionLandscape')
# Essence 4.0.0 and earlier kept a checksum file beside the portrait. Only their records still name it.
DIGEST = 'portrait.md.sha256'
DOCUMENT = 'portrait.md'
# Why a request or an old record that would change the portrait is refused.
PORTRAIT = 'learning no longer changes the portrait'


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


def facts_run(args):
    """A facts run (capability facts: 1): the model does not see again what is saved already or repeated from memory,
    and the answer is checked against the very messages prepared."""
    value = args.get('facts', False)
    schema.require(type(value) is bool and (not value or version(args) == learning.VERSION))
    return value


def cards_run(args):
    """A cards run (capability cards: 1): landscapes learn through their cards; changed pages get dates."""
    value = args.get('cards', False)
    schema.require(type(value) is bool and (not value or version(args) == learning.VERSION))
    if 'actionLandscape' in args:
        schema.require(value and isinstance(args['actionLandscape'], str))
    return value


def system(args):
    return learning.CARDS_SYSTEM if cards_run(args) else learning.SYSTEM


def requested(args):
    """The targets of a new request: landscapes only. Grammar 1 knew only portrait sections."""
    cards_run(args)
    targets = learning.selected(args) if version(args) == learning.VERSION else None
    if targets is None or any(document == 'portrait' for document, _ in targets):
        raise learning.Refused(PORTRAIT)
    return targets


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


def side_files(fd, targets):
    """Texts and file identities of the cards and history files of the selected landscapes; '' when absent."""
    import essence_content as content
    from essence_journal import PLACES
    texts, identities = {}, {}
    for document, _ in targets:
        if not document.startswith('landscape:') or document == learning.NEW:
            continue
        for kind in ('cards', 'history'):
            key = kind + ':' + document[10:]
            raw = identity = None
            try:
                with content.folder(fd, kind) as folder:
                    raw, identity = image(folder, document[10:] + '.md', PLACES[kind][1])
                texts[key] = (raw or b'').decode('utf-8')
            except FileNotFoundError:
                texts[key] = ''
            except UnicodeError:
                raise schema.Invalid() from None
            identities[key] = identity
    return texts, identities


def known_texts(fd):
    """Every document a planted web address could hide behind: portrait, stories, landscapes, cards, strokes, brushes."""
    import essence_content as content
    texts = []
    for kind in ('portrait', 'stories', 'landscape', 'cards', 'stroke', 'brush'):
        for identifier in content.ids(fd, kind):
            texts.append(content.read_bytes(fd, identifier).decode('utf-8', 'replace'))
    return texts


def base(fd, args, targets):
    meta = require_native(fd)
    raw, portrait_id = image(fd, DOCUMENT, schema.MAX_PORTRAIT)
    if raw is None:
        unsafe()
    st = os.fstat(fd)
    identity = [meta['storeId'], st.st_dev, st.st_ino]
    texts, extra, existing = landscapes(fd, targets)
    snapshot = learning.Snapshot(raw, identity, args, targets, texts, existing)
    if snapshot.cards:
        snapshot.files, more = side_files(fd, targets)
        extra.update(more)
    snapshot.identities = {'portrait': portrait_id, **extra}
    return snapshot


def bound(fd, args):
    snapshot = base(fd, args, learning.selected(args))
    token = args['snapshotId']
    schema.require(isinstance(token, str) and len(token) == 64 and all(c in '0123456789abcdef' for c in token))
    snapshot.bind(token[:32])
    if snapshot.id != token:
        # A proposal prepared by Essence 4.0.0 or earlier also bound the identity of the checksum file.
        # It stays in the snapshot: a facts run binds the same ID again from its messages.
        snapshot.identities['digest'] = image(fd, DIGEST, 256)[1]
        snapshot.bind(token[:32])
    if snapshot.id != token:
        raise StoreError('conflict', 'The proposal no longer matches its source or store snapshot.')
    return snapshot


def landscape_warnings(fd, outcome):
    import essence_landscapes as landscapes_check
    touched = [d for d in outcome.changes if d.startswith('landscape:')]
    checker = landscapes_check.Store(fd)
    checker.cache.update({d: after for d, (_, after) in outcome.changes.items() if d in touched})
    return checker.check(touched)


def validated(fd, args):
    """Snapshot, rendered outcome, checked suggestions and the store texts used as known hosts."""
    snapshot = bound(fd, args)
    if 'messages' in args:
        schema.check_messages(args['messages'])
        snapshot.payload(args['messages'], system=system(args))
        if snapshot.id != args['snapshotId']:
            raise StoreError('conflict', 'The messages are not the ones this proposal was prepared from.')
    edits, suggestions = learning.parse_output(args['output'], snapshot)
    known = known_texts(fd)
    outcome = learning.render(snapshot, edits, known)
    outcome.warnings = landscape_warnings(fd, outcome)
    return snapshot, outcome, suggestions, known


def memory_corpus(fd, known):
    """Every memory text a turn can carry: the documents plus the newest sketchbook lines."""
    import essence_content as content
    sketches = [item['text'] for item in content.recent_sketches(fd, 65_536)]
    return facts.corpus([*known, *sketches])


def model_view(fd, messages, known):
    """What the model reads in a facts run: a "remember this" message is already saved, and agent text loses
    the sentences it repeated from memory, so neither is learned again."""
    memory = memory_corpus(fd, known)
    return [{'role': m['role'], 'text': facts.SAVED if m['role'] == 'user' and facts.explicit_text(m['text'])
             is not None else m['text'] if m['role'] == 'user' else facts.without_echo(m['text'], memory)}
            for m in messages]


def prepare(args):
    with errors():
        schema.fields(args, (*COMMON, 'messages'), (*OPTIONAL, 'includeTargetText'))
        schema.check_messages(args['messages'])
        targets = requested(args)
        compact = 'includeTargetText' in args
        run = facts_run(args)
        if compact:
            schema.require(args['includeTargetText'] is False and len(targets) == 1
                           and targets[0][0] != learning.NEW and not run)
        with open_store(args['path'], exclusive=False) as fd:
            snapshot = base(fd, args, targets)
            if run:
                return snapshot.payload(args['messages'], system=system(args),
                                        view=model_view(fd, args['messages'], known_texts(fd)))
            return snapshot.payload(args['messages'], False) if compact else snapshot.payload(args['messages'])


def asked(outcome):
    """Lessons the model could not settle: the host tells the agent to ask the person. Nothing was changed."""
    return {'ask': outcome.ask} if outcome.ask else {}


def validate(args):
    with errors():
        schema.fields(args, (*COMMON, 'snapshotId', 'output'), (*OPTIONAL, 'messages'))
        requested(args)
        schema.require(('messages' in args) == facts_run(args))
        with open_store(args['path'], exclusive=False) as fd:
            _, outcome, suggestions, _ = validated(fd, args)
            return {'edits': outcome.applied, 'skipped': outcome.skipped, 'warnings': outcome.warnings,
                    'suggestions': len(suggestions), **asked(outcome)}


OPERATIONS = {'proposal.prepare': prepare, 'proposal.validate': validate}
# synthesis: 3 learns into landscapes only: a request for a portrait section, or without schemaVersion 2, is refused.
# facts: 1 adds facts runs, learning.remember and fact labels in proposal.list.
CAPABILITIES = {'synthesis': 3, 'landscapeAppend': 1, 'facts': 1}
