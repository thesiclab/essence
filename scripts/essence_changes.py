"""Proposal review, range accounting and audited undo under the canonical store lock."""
from contextlib import contextmanager, nullcontext
import datetime
import json
import os
import re
import uuid

import essence_cards as cards
import essence_facts as facts
import essence_journal as journal
import essence_learning as learning
import essence_proposal as proposal
import essence_proposal_schema as schema
from essence_store import StoreError, fd_at, open_store, require_native, unsafe

INBOX = 'synthesis-inbox.md'
HOST = re.compile(r'[a-z0-9-][a-z0-9.-]{0,252}\Z')  # As the scan names a web host: lower case, without the port.
PREVIEW = 16_384  # Characters of one text in the undo preview of a save: a history file may exceed the wire limit.


def conflict(message):
    raise StoreError('conflict', message)


def stream(source):
    return tuple(source[k] for k in schema.SOURCE_IDS[:3])


def interval(s):
    return (*stream(s), s['start'], s['end'])


def opaque():
    return uuid.uuid4().hex


class History:
    def __init__(self, db, identity):
        self.names = journal.event_names(db)
        self.proposals = {}
        self.latest = {}
        self.decisions = {}
        self.edits = {}  # browse.edit of the portrait, portrait.setName, memory.save and the undo of one.
        self.undone = set()
        self.last_writer = {}
        try:
            for name in self.names:
                event = journal.read_event(db, name, identity)
                journal.check_displaced(db, event, committed=True)
                if event['kind'] == 'edit':
                    for target in event['files']:
                        self.last_writer[target] = event['transactionId']
                    self.edits[event['transactionId']] = event
                    self.undone.add(event.get('undoOf'))
                    continue  # direct edits are not learned proposals
                pid, kind = event['proposalId'], event['kind']
                if kind == 'record':
                    schema.require(pid not in self.proposals and not event['files']
                                   and journal.HASH.fullmatch(event['snapshotId'])
                                   and journal.HASH.fullmatch(event['outputHash'])
                                   and event['requestHash'] == event['snapshotId'][:32])
                    if event.get('schemaVersion', 1) == learning.VERSION:
                        selected = learning.selected(dict(source=event['source'], model=event['model'],
                                                          targets=learning.wire_targets(event['targets'])))
                        schema.require(selected == event['targets'])
                        learning.checked_edits(event['edits'], selected, event['requestHash'],
                                               event.get('remembered') is True, event.get('cards') is True)
                        learning.checked_suggestions(event['suggestions'])
                    else:
                        schema.require('schemaVersion' not in event)
                        selected = schema.selected(dict(source=event['source'], model=event['model'],
                            targets=[dict(documentId='portrait', sectionId=k) for k in event['targets']]))
                        schema.checked_edits(event['edits'], selected, event['requestHash'])
                    event['status'] = 'pending'
                    self.proposals[pid] = event
                    self.latest[interval(event['source'])] = event
                else:
                    record = self.proposals[pid]
                    schema.require(event['transactionId'] not in self.decisions)
                    for target in event['files']:
                        self.last_writer[target] = event['transactionId']
                    self.decisions[event['transactionId']] = event
                    if kind == 'undo':
                        parent = self.decisions[event['undoOf']]
                        schema.require(parent['kind'] == 'approve' and parent['proposalId'] == pid
                                       and parent['transactionId'] not in self.undone and event['files'])
                        self.undone.add(event['undoOf'])
                    else:
                        schema.require(record['status'] == 'pending' and
                                       bool(event['files']) == bool(kind == 'approve' and record['edits']))
                        record['status'] = 'approved' if kind == 'approve' else 'rejected'
        except (TypeError, KeyError, ValueError, schema.Invalid):
            unsafe()

    def match(self, source):
        record = self.latest.get(interval(source))
        if record is not None and record['source'] == source:
            return record['status'], record
        key = stream(source)
        boundaries = (source['firstId'], source['lastId'])
        for row in self.latest.values():
            other = row['source']
            if stream(other) == key and (
                    (source['start'] <= other['end'] and source['end'] >= other['start'])
                    or other['firstId'] in boundaries or other['lastId'] in boundaries):
                return 'overlap', None
        return 'unseen', None

    def lookup(self, table, key):
        schema.ident(key)
        item = table.get(key)
        if item is None:
            conflict('No matching record exists in this store.')
        return item


@contextmanager
def transaction(args, create=False):
    with proposal.errors(), open_store(args['path'], exclusive=True, allow_interrupted=True) as root:
        meta = require_native(root)
        with journal.state(root, create) as db:
            recovered = journal.recover(root, db, meta['storeId'])
            yield root, db, meta['storeId'], recovered


def recover(args):
    with transaction(args) as (_, _, _, recovered):
        return {'recovered': recovered}


def summary(r):
    item = {k: r[k] for k in ('proposalId', 'status', 'source', 'model')}
    labels = [label for e in r['edits'] if ('append' in e or 'card' in e) and (label := facts.label(e['reason']))]
    if labels:
        # facts: 1. Each learned fact's label: change, correction or ambiguous.
        item['labels'] = labels
    return item


def result(r):
    return {k: r[k] for k in ('proposalId', 'status')}


def changes(r, reverse=False):
    if r.get('schemaVersion', 1) == learning.VERSION:
        return learning.review(r['edits'], reverse)
    # Append-only grammar: the exact user-visible delta is a new bullet, not the whole section.
    return [{'documentId': e['documentId'], 'sectionId': e['sectionId'], 'reason': e['reason'],
             'before': '- '+e['append'] if reverse else '', 'after': '' if reverse else '- '+e['append']}
            for e in r['edits']]


def edited(before, after, document='portrait', reason='Edited directly.'):
    """The lines an edit changes, from the first to the last one that differs. An absent file has none."""
    a, b = ((data or b'').decode().splitlines(keepends=True) for data in (before, after))
    same = next((n for n, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    del a[:same], b[:same]
    while a and b and a[-1] == b[-1]:
        del a[-1], b[-1]
    return {'documentId': document, 'reason': reason, 'before': ''.join(a), 'after': ''.join(b)}


def reverse_changes(tx, files):
    """What the undo of a direct edit changes, for its preview."""
    if 'documentId' not in tx:
        return [edited(*files['portrait'])]
    items = [edited(*pair, document, tx['reason']) for document, pair in files.items()]
    return [dict(item, before=item['before'][:PREVIEW], after=item['after'][:PREVIEW],
                 truncated=max(len(item['before']), len(item['after'])) > PREVIEW) for item in items]


def write_inbox(root, suggestions, known):
    """Append the model's suggestions that pass the scan to the store's inbox; never applied anywhere else."""
    lines, dropped = learning.inbox_lines(suggestions, datetime.date.today().isoformat(), known)
    if lines:
        with fd_at(root, INBOX, os.O_RDWR | os.O_APPEND | os.O_CREAT) as fd:
            st = os.fstat(fd)
            if st.st_mode & 0o7777 != 0o600:
                os.fchmod(fd, 0o600)
            data = ''.join(lines).encode()
            if st.st_size and os.pread(fd, 1, st.st_size - 1) != b'\n':
                data = b'\n' + data
            os.write(fd, data)
            os.fsync(fd)
    return dropped


def proposal_args(r):
    """Arguments that validate a recorded proposal again against the live store."""
    output = {'schemaVersion': learning.VERSION, 'requestHash': r['requestHash'], 'edits': r['edits']}
    return dict(source=r['source'], model=r['model'], snapshotId=r['snapshotId'], schemaVersion=learning.VERSION,
                output=json.dumps(output, ensure_ascii=False), targets=learning.wire_targets(r['targets']),
                **({'cards': True} if r.get('cards') is True else {}))


def landing(root, snapshot, outcome):
    """The files an outcome changes, as (before, after) bytes, and the file identities they replace."""
    files, expected = {}, {}
    for document, (before, after) in outcome.changes.items():
        data = None if after is None else after.encode()
        files[document] = (None if before is None else before.encode(), data)
        expected[document] = snapshot.identities.get(document)
        if before is None:
            journal.make_folder(root, document)
    return files, expected


def pending_list(args):
    """The portrait facts of Essence 5 and earlier that a profile left waiting for review, by section."""
    schema.ident(args['profileId'])
    with transaction(args) as (_, db, identity, _):
        return {'sections': facts.pending(History(db, identity).proposals.values(), args['profileId'])}


def fact_source(source, kind, number):
    """A source of its own for one message of a range: the same range on a stream that never overlaps it."""
    branch = f"{source['branchId']}:{kind}:{number}"
    schema.ident(branch)
    return dict(source, branchId=branch)


def commit_record(root, db, identity, history, event):
    """Record one proposal and keep the in-memory history current for the next record in this transaction."""
    journal.commit(root, db, identity, history.names, event, {})
    history.names.append(event['file'])
    event['status'] = 'pending'
    history.proposals[event['proposalId']] = event
    history.latest[interval(event['source'])] = event


def held(r):
    """{"held": true} for a record of Essence 5 or earlier whose facts all wait for review."""
    return {'held': True} if facts.held_record(r) else {}


def remember(args):
    """Save each user message that starts with "remember this" as the person's exact words, without a model.
    entries: [{"source", "text"}], one per user message, each with a source of its own (one journal entry).
    A message saved before, even one undone since, is never saved again. It becomes a card of the landscape it
    matches best, else of actionLandscape. What could not be saved comes back in unsaved, so the host can tell the
    agent. A host that does not send cards: true expects the portrait to hold the words, so it is refused."""
    import essence_content as content
    schema.require(type(args.get('cards', False)) is bool)
    if not args.get('cards'):
        raise learning.Refused('remember this is saved as a card, send cards true')
    entries = args['entries']
    schema.require(isinstance(entries, list) and 1 <= len(entries) <= 128)
    for entry in entries:
        schema.fields(entry, ('source', 'text'))
        schema.source(entry['source'])
    schema.check_messages([{'role': 'user', 'text': e['text']} for e in entries])
    saved, refused, unsaved = 0, 0, []
    with transaction(args, create=True) as (root, db, identity, _):
        history = History(db, identity)
        for entry in entries:
            text = facts.explicit_text(entry['text'])
            if text is None:
                continue
            source = fact_source(entry['source'], 'remember', 0)
            if history.match(source)[1] is not None:
                continue
            span = ' '.join(text.split())
            match = content.best_landscape(root, span)
            action = args.get('actionLandscape')
            place = match[0] if match else action if action in content.ids(root, 'landscape') else None
            if place is None:
                unsaved.append({'text': span, 'reason': 'no-landscape'})
                continue
            request = dict(source=source, model={'provider': 'essence', 'id': 'remember-this'}, schemaVersion=2,
                           targets=[{'documentId': place}], cards=True)
            snapshot = proposal.base(root, request, proposal.requested(request))
            held = cards.parse(snapshot.files['cards:' + place[10:]])
            if any(c.text == span for c in held):
                continue
            snapshot.payload([{'role': 'user', 'text': entry['text']}])
            edit = {'documentId': place, 'reason': facts.REMEMBERED, 'card': cards.remembered(span, held),
                    'baseHash': learning.target_hash(snapshot.request_hash, place, None)}
            try:
                learning.checked_edits([edit], snapshot.targets, snapshot.request_hash, True, True)
                outcome = learning.render(snapshot, [edit], proposal.known_texts(root))
                if not outcome.applied:
                    raise learning.Refused('scan')
            except (schema.Invalid, learning.Refused):
                refused += 1  # Too long, or it looks planted. Never saved.
                unsaved.append({'text': span, 'reason': 'refused'})
                continue
            event = dict(kind='record', proposalId=opaque(), model=request['model'], source=source,
                         snapshotId=snapshot.id, requestHash=snapshot.request_hash,
                         outputHash=schema.digest(schema.encoded(span)), schemaVersion=2, targets=snapshot.targets,
                         edits=[edit], suggestions=[], skipped=[], warnings=[], remembered=True, cards=True)
            commit_record(root, db, identity, history, event)
            approval = dict(kind='approve', transactionId=opaque(), proposalId=event['proposalId'])
            journal.commit(root, db, identity, history.names, approval, *landing(root, snapshot, outcome))
            history.names.append(approval['file'])
            event['status'] = 'approved'
            saved += 1
    return {'saved': saved, 'refused': refused, **({'unsaved': unsaved} if unsaved else {})}


def save_outcome(root, document, form, value, allowed):
    """(snapshot, outcome) of one memory.save. Raises Refused or a conflict before anything is written."""
    import essence_content as content
    kind, _, slug = document.partition(':')
    exists = document in content.ids(root, kind)
    if exists == (form == 'create'):
        conflict('A document with that ID already exists.' if exists else 'No document has that ID.')
    # Not a learning run: no source and no model, only the documents.
    snapshot = proposal.base(root, {'source': None, 'model': None, 'cards': True},
                             [] if form == 'create' else [[document, None]])
    if form == 'remove':
        texts = {document: snapshot.landscapes[slug], **snapshot.files}
        return snapshot, learning.Outcome({k: (text, None) for k, text in texts.items() if snapshot.identities[k]},
                                          [], [], None)
    known, page = proposal.known_texts(root) + ['https://' + host for host in allowed], kind == 'landscape'
    if form == 'create':
        text = value if value.endswith('\n') else value + '\n'
        changes = {document: (None, cards.dated('', text, cards.now()) if page else text)}
        learning.check(snapshot, changes, document if page else None, known, {}, ())
        return snapshot, learning.Outcome(changes, [], [], document)
    snapshot.cards = page  # Only a landscape has dates and a history file.
    outcome = learning.render(snapshot, [{'documentId': document, 'replace': value}], known)
    if outcome.skipped:
        raise learning.Refused(outcome.skipped[0]['reason'])
    return snapshot, outcome


def save(args):
    """Create, change or remove one document in one journal transaction. history.undo takes its transactionId.
    The engine cannot ask the person: the host gets their yes before it sends remove or allowHosts."""
    document = args['id']
    if (not isinstance(document, str) or not journal.PLACED.fullmatch(document)
            or document.partition(':')[0] not in journal.SAVED or document == learning.NEW):
        raise StoreError('invalid_request', 'Send the ID of a landscape, stroke or brush. landscape:new is reserved.')
    try:
        schema.prose(args['reason'], 192)
    except schema.Invalid:
        raise StoreError('invalid_request', 'Send a short reason in plain words: at most 192 bytes, without code, '
                         'paths, file names or links.') from None
    forms = [form for form in ('create', 'replace', 'remove') if form in args]
    schema.require(len(forms) == 1)
    form, value = forms[0], args[forms[0]]
    if form == 'remove':
        schema.require(value is True and document.startswith('landscape:'))
    elif form == 'create':
        schema.require(isinstance(value, str) and value.strip() and '\x00' not in value)
        schema.encoded(value)
    else:
        schema.fields(value, ('old', 'new'))
        old, new = value['old'], value['new']
        schema.require(isinstance(old, str) and isinstance(new, str) and old and old != new and '\x00' not in new)
    allowed = args.get('allowHosts', [])
    if 'allowHosts' in args:
        schema.require(not document.startswith('landscape:') and isinstance(allowed, list) and allowed
                       and all(isinstance(host, str) and HOST.fullmatch(host) for host in allowed))
    with transaction(args) as (root, db, identity, _):
        names = History(db, identity).names
        try:
            snapshot, outcome = save_outcome(root, document, form, value, allowed)
        except learning.Refused as refused:
            # Name the hosts only when a yes to all of them would let this save through.
            ask = not document.startswith('landscape:') and all(map(HOST.fullmatch, refused.new_hosts))
            raise StoreError('refused', f'Nothing was saved: {refused.reason}.',
                             refused.new_hosts if ask else ()) from None
        event = dict(kind='edit', transactionId=opaque(), documentId=document, reason=args['reason'])
        with (nullcontext(db) if db is not None else journal.state(root, True)) as dest:
            journal.commit(root, dest, identity, names, event, *landing(root, snapshot, outcome))
        return {'id': document, 'transactionId': event['transactionId']}


def record(args):
    with proposal.errors():
        schema.fields(args, (*proposal.COMMON, 'snapshotId', 'output'),
                      (*proposal.OPTIONAL, 'retryRejected', 'messages'))
        targets = proposal.requested(args)
        schema.require(('messages' in args) == proposal.facts_run(args))
        schema.require(type(args.get('retryRejected', False)) is bool)
        raw = args['output']
        schema.require(isinstance(raw, str))
        output = schema.encoded(raw)
        schema.require(0 < len(output) <= schema.MAX_OUTPUT)
        output_hash = schema.digest(output)
    with transaction(args) as (root, db, identity, _):
        history = History(db, identity)
        status, existing = history.match(args['source'])
        if status == 'overlap':
            conflict('The source overlaps a recorded range.')
        if existing and not (status == 'rejected' and args.get('retryRejected')):
            if (existing['snapshotId'] != args['snapshotId'] or existing['model'] != args['model']
                    or existing['targets'] != list(targets) or existing['outputHash'] != output_hash):
                conflict('A different submission already exists for this source range.')
            return result(existing)
        snapshot, outcome, suggestions, known = proposal.validated(root, args)
        edits = outcome.applied
        reply = dict(skipped=outcome.skipped, warnings=outcome.warnings)
        extra = dict(schemaVersion=learning.VERSION, suggestions=suggestions, **reply,
                     **({'cards': True} if snapshot.cards else {}))
        reply.update(proposal.asked(outcome))
        event = dict(kind='record', proposalId=opaque(), model=args['model'], source=args['source'],
                     snapshotId=snapshot.id, requestHash=snapshot.request_hash, outputHash=output_hash,
                     targets=list(targets), edits=edits, **extra)
        with (nullcontext(db) if db is not None else journal.state(root, True)) as dest:
            journal.commit(root, dest, identity, history.names, event, {})
        # Nothing to approve: the suggestions reach the inbox now. Otherwise on approval.
        reply['suggestionsDropped'] = 0 if edits else write_inbox(root, suggestions, known)
        return {'proposalId': event['proposalId'], 'status': 'pending', **reply}


def status(args):
    with transaction(args) as (_, db, identity, _):
        schema.source(args['source'])
        status, r = History(db, identity).match(args['source'])
        return {'status': status, **({'proposalId': r['proposalId'], **held(r)} if r else {})}


def cursors(args):
    with transaction(args) as (_, db, identity, _):
        for field in schema.SOURCE_IDS[:3]:
            schema.ident(args[field])
        key = stream(args)
        items = {'accepted': [], 'rejected': [], 'pending': []}
        for row in History(db, identity).latest.values():
            if stream(row['source']) == key:
                items['accepted' if row['status'] == 'approved' else row['status']].append(row['source'])
        for sources in items.values():
            sources.sort(key=lambda s: s['start'])
        return items


def review(args):
    with transaction(args) as (_, db, identity, _):
        h = History(db, identity)
        r = h.lookup(h.proposals, args['proposalId'])
        return dict(summary(r), changes=changes(r), **({'warnings': r['warnings']} if 'warnings' in r else {}))


def decide(args, kind):
    terminal = 'approved' if kind == 'approve' else 'rejected'
    with transaction(args) as (root, db, identity, _):
        h = History(db, identity)
        r = h.lookup(h.proposals, args['proposalId'])
        if r['status'] == terminal:
            return result(r)
        if r['status'] != 'pending':
            conflict('This proposal already has a different decision.')
        files = {}
        expected = {}
        known = None
        if kind == 'approve' and any(e['documentId'] == 'portrait' for e in r['edits']):
            raise learning.Refused(proposal.PORTRAIT)
        if kind == 'approve' and r.get('schemaVersion', 1) == learning.VERSION:
            snapshot, outcome, _, known = proposal.validated(root, proposal_args(r))
            files, expected = landing(root, snapshot, outcome)
        event = dict(kind=kind, transactionId=opaque(), proposalId=r['proposalId'])
        journal.commit(root, db, identity, h.names, event, files, expected)
        if known is not None and r['edits']:
            write_inbox(root, r['suggestions'], known)
        return {'proposalId': r['proposalId'], 'status': terminal}


def saved(row, undone):
    """One memory.save in history.list."""
    before, after = row['files'][row['documentId']]
    return {'kind': 'create' if before is None else 'remove' if after is None else 'replace',
            'transactionId': row['transactionId'], 'id': row['documentId'], 'reason': row['reason'],
            'undone': row['transactionId'] in undone}


def listing(args, audit):
    schema.require(type(args.get('saves', False)) is bool)
    with transaction(args) as (_, db, identity, _):
        offset, limit = args.get('offset', 0), args.get('limit', 20)
        schema.require(type(offset) is int and offset >= 0 and type(limit) is int and 1 <= limit <= 50)
        schema.ident(args['profileId'])
        h = History(db, identity)
        rows = list((h.decisions if audit else h.proposals).values())
        if args.get('saves'):
            # A save belongs to the store, not to a profile. Its undo shows as undone.
            rows += [e for e in h.edits.values() if 'documentId' in e and 'undoOf' not in e]
            rows.sort(key=lambda row: row['file'])
        page, skipped = [], 0
        for row in reversed(rows):
            r = None if 'documentId' in row else h.proposals[row['proposalId']]
            if r and r['source']['profileId'] != args['profileId']:
                continue
            if skipped < offset:
                skipped += 1
                continue
            if len(page) == limit:
                return {'items': page, 'nextOffset': offset+limit}
            item = summary(r) if r else saved(row, h.undone)
            if audit and r:
                item.update(kind=row['kind'], transactionId=row['transactionId'])
            page.append(item)
        return {'items': page, 'nextOffset': None}


def undo(args, preview):
    with transaction(args) as (root, db, identity, _):
        h = History(db, identity)
        tx = h.lookup({**h.decisions, **h.edits}, args['transactionId'])
        edit = tx['kind'] == 'edit'
        save = {k: tx[k] for k in ('documentId', 'reason') if edit and k in tx}
        if (tx['kind'] not in ('approve', 'edit') or not tx['files'] or tx['transactionId'] in h.undone
                or save and 'undoOf' in tx):
            conflict('This transaction has no changes available to undo.')
        # Records of Essence 4.0.0 and earlier also hold the checksum file. Undo leaves that file as it is.
        kinds = [k for k in tx['files'] if k != 'digest']
        if any(h.last_writer[k] != tx['transactionId'] for k in kinds):
            conflict('A later transaction touched these files. Its changes cannot be undone by this transaction.')
        # The content must be what this change wrote. The commit then holds each file to its identity as of now.
        expected = {k: journal.live_identity(root, k) for k in kinds}
        if any(journal.content(expected[k]) != tx['files'][k][1] for k in kinds):
            journal.conflict()
        files = {}
        for kind in kinds:
            before, after = (journal.load_blob(db, key, kind) for key in tx['files'][kind])
            files[kind] = (after, before)
        if preview:
            return {'transactionId': args['transactionId'],
                    'changes': reverse_changes(tx, files) if edit else changes(h.proposals[tx['proposalId']], True)}
        for kind, (now, _) in files.items():
            if now is None:
                journal.make_folder(root, kind)
        event = dict(kind='edit', transactionId=opaque(), undoOf=tx['transactionId'], **save) if edit else dict(
            kind='undo', transactionId=opaque(), proposalId=tx['proposalId'], undoOf=tx['transactionId'])
        journal.commit(root, db, identity, h.names, event, files, expected)
        return {k: event[k] for k in ('transactionId', 'undoOf')}


def operation(handler, required=(), optional=()):
    def checked(args):
        with proposal.errors():
            schema.fields(args, ('path', *required), optional)
            return handler(args)
    return checked


PAGE = ('offset', 'limit')
PID = ('proposalId',)
TID = ('transactionId',)
OPERATIONS = {
    'proposal.record': record,
    'proposal.status': operation(status, ('source',)),
    'proposal.cursors': operation(cursors, schema.SOURCE_IDS[:3]),
    'proposal.list': operation(lambda a: listing(a, False), ('profileId',), PAGE),
    'proposal.review': operation(review, PID),
    'proposal.approve': operation(lambda a: decide(a, 'approve'), PID),
    'proposal.reject': operation(lambda a: decide(a, 'reject'), PID),
    'proposal.recover': operation(recover),
    'learning.remember': operation(remember, ('entries',), ('cards', 'actionLandscape')),
    'learning.pendingFacts': operation(lambda a: pending_list(a), ('profileId',)),
    'memory.save': operation(save, ('id', 'reason'), ('create', 'replace', 'remove', 'allowHosts')),
    'history.list': operation(lambda a: listing(a, True), ('profileId',), (*PAGE, 'saves')),
    'history.previewUndo': operation(lambda a: undo(a, True), TID),
    'history.undo': operation(lambda a: undo(a, False), TID),
}
CAPABILITIES = {'proposal': 1, 'history': 1, 'memorySave': 1}
