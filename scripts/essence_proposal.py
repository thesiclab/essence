"""Read-only synthesis preparation and validation on a native store snapshot."""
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
    """A facts run (capability facts: 1): the portrait learns only facts quoted from the user's messages."""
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
    return learning.CARDS_SYSTEM if cards_run(args) else learning.FACTS_SYSTEM


def selected(args):
    cards_run(args)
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
    """Every document a planted web address could hide behind: portrait, landscapes, cards, strokes, brushes."""
    import essence_content as content
    texts = []
    for kind in ('portrait', 'landscape', 'cards', 'stroke', 'brush'):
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
    if version(args) == learning.VERSION:
        texts, extra, existing = landscapes(fd, targets)
        snapshot = learning.Snapshot(raw, identity, args, targets, texts, existing)
        if snapshot.cards:
            snapshot.files, more = side_files(fd, targets)
            extra.update(more)
    else:
        extra = {}
        snapshot = schema.Snapshot(raw, identity, args, targets)
    snapshot.identities = {'portrait': portrait_id, **extra}
    return snapshot


def bound(fd, args):
    snapshot = base(fd, args, selected(args))
    token = args['snapshotId']
    schema.require(isinstance(token, str) and len(token) == 64 and all(c in '0123456789abcdef' for c in token))
    snapshot.bind(token[:32])
    if snapshot.id != token:
        # A proposal recorded by Essence 4.0.0 or earlier also bound the identity of the checksum file.
        identities = snapshot.identities
        snapshot.identities = dict(identities, digest=image(fd, DIGEST, 256)[1])
        snapshot.bind(token[:32])
        snapshot.identities = identities
    if snapshot.id != token:
        raise StoreError('conflict', 'The proposal no longer matches its source or store snapshot.')
    return snapshot


def validated(fd, args):
    snapshot = bound(fd, args)
    edits = schema.parse_output(args['output'], snapshot)
    return snapshot, edits, snapshot.render(edits)


def landscape_warnings(fd, outcome):
    import essence_landscapes as landscapes_check
    touched = [d for d in outcome.changes if d.startswith('landscape:')]
    checker = landscapes_check.Store(fd)
    checker.cache.update({d: after for d, (_, after) in outcome.changes.items() if d in touched})
    return checker.check(touched)


def validated_v2(fd, args):
    """Snapshot, rendered outcome, checked suggestions and the store texts used as known hosts."""
    snapshot = bound(fd, args)
    edits, suggestions, _ = learning.parse_output(args['output'], snapshot)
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


class Facts:
    """A checked facts answer: the main outcome (landscape edits and the facts that save by themselves) and
    the facts that wait for review, each rendered alone."""

    def __init__(self, snapshot, outcome, suggestions, known, held, kept, skipped):
        self.snapshot, self.outcome, self.suggestions, self.known = snapshot, outcome, suggestions, known
        self.held, self.kept, self.skipped = held, kept, skipped


def validated_facts(fd, args, pending):
    """Check a facts answer against the very messages prepared. pending: {sectionId: [{"id", "text"}]}."""
    snapshot = bound(fd, args)
    schema.check_messages(args['messages'])
    snapshot.payload(args['messages'], system=system(args))
    if snapshot.id != args['snapshotId']:
        raise StoreError('conflict', 'The messages are not the ones this proposal was prepared from.')
    edits, suggestions, items = learning.parse_output(args['output'], snapshot, facts=True)
    # The portrait changes only through facts, except the section 11 line a new landscape needs.
    schema.require(all(e['documentId'] != 'portrait' or e['sectionId'] == 'landscapes' for e in edits))
    sections = [s for d, s in snapshot.targets if d == 'portrait' and s != 'landscapes']
    try:
        found, skipped = facts.checked(items, args['messages'], sections,
                                       {s: [p['id'] for p in rows] for s, rows in pending.items()})
    except facts.Invalid:
        raise schema.Invalid() from None
    known = known_texts(fd)
    kept, held = [], []
    for fact in found:
        section = fact['sectionId']
        edit = {'documentId': 'portrait', 'sectionId': section, 'reason': facts.reason(fact['label'], fact['held']),
                'baseHash': learning.target_hash(snapshot.request_hash, 'portrait', section), 'append': fact['span']}
        why = None
        if facts.duplicate(fact['span'], snapshot.target_text('portrait', section)) or any(
                f['sectionId'] == section and f['span'] == fact['span'] for f in kept + held):
            why = 'already in memory'
        else:
            try:
                schema.prose(fact['span'], 768)
                # Rendered alone first: a planted or oversized line is left out, not the whole run.
                learning.render(snapshot, [edit], known)
            except (schema.Invalid, learning.Refused):
                why = 'not plain prose or looks planted'
        if why:
            skipped.append({'fact': fact['message'], 'reason': why})
            continue
        fact['edit'] = edit
        (held if fact['held'] else kept).append(fact)
    outcome = learning.render(snapshot, edits + [f['edit'] for f in kept], known)
    outcome.warnings = landscape_warnings(fd, outcome)
    return Facts(snapshot, outcome, suggestions, known, held, kept, skipped)


def prepare(args):
    with errors():
        schema.fields(args, (*COMMON, 'messages'), (*OPTIONAL, 'includeTargetText'))
        schema.check_messages(args['messages'])
        targets = selected(args)
        compact = 'includeTargetText' in args
        run = facts_run(args)
        if compact:
            schema.require(args['includeTargetText'] is False and version(args) == learning.VERSION
                           and len(targets) == 1 and targets[0][0] not in ('portrait', learning.NEW) and not run)
        with open_store(args['path'], exclusive=False) as fd:
            snapshot = base(fd, args, targets)
            if run:
                import essence_changes as changes
                return snapshot.payload(args['messages'], system=system(args),
                                        pending=changes.pending_facts(fd, args['source']['profileId']),
                                        view=model_view(fd, args['messages'], known_texts(fd)))
            return snapshot.payload(args['messages'], False) if compact else snapshot.payload(args['messages'])


def facts_reply(checked, proposal=None):
    """What a host shows: each fact's label, whether it waits for review, and the proposal that holds it."""
    return {'facts': [{'label': f['label'], 'held': f['held'], 'proposalId': f.get('proposalId', proposal)}
                      for f in checked.kept + checked.held], 'factsSkipped': checked.skipped,
            **asked(checked.outcome)}


def asked(outcome):
    """Lessons the model could not settle: the host tells the agent to ask the person. Nothing was changed."""
    return {'ask': outcome.ask} if outcome.ask else {}


def validate(args):
    with errors():
        schema.fields(args, (*COMMON, 'snapshotId', 'output'), (*OPTIONAL, 'messages'))
        schema.require(('messages' in args) == facts_run(args))
        with open_store(args['path'], exclusive=False) as fd:
            if facts_run(args):
                import essence_changes as changes
                checked = validated_facts(fd, args, changes.pending_facts(fd, args['source']['profileId']))
                outcome = checked.outcome
                return {'edits': outcome.applied, 'skipped': outcome.skipped, 'warnings': outcome.warnings,
                        'suggestions': len(checked.suggestions), **facts_reply(checked)}
            if version(args) == learning.VERSION:
                _, outcome, suggestions, _ = validated_v2(fd, args)
                return {'edits': outcome.applied, 'skipped': outcome.skipped, 'warnings': outcome.warnings,
                        'suggestions': len(suggestions), **asked(outcome)}
            _, edits, _ = validated(fd, args)
            return {'edits': edits}


OPERATIONS = {'proposal.prepare': prepare, 'proposal.validate': validate}
# Grammar 2 adds landscapes and surgical edits; requests without schemaVersion 2 keep grammar 1.
# facts: 1 adds facts runs, learning.remember and fact labels in proposal.list.
CAPABILITIES = {'synthesis': 2, 'landscapeAppend': 1, 'facts': 1}
