"""Proposal review, range accounting and audited undo under the canonical store lock."""
from contextlib import contextmanager, nullcontext
import datetime
import json
import os
import uuid

import essence_cards as cards
import essence_facts as facts
import essence_journal as journal
import essence_learning as learning
import essence_proposal as proposal
import essence_proposal_schema as schema
from essence_store import StoreError, fd_at, mkdir_at, open_store, require_native, unsafe

INBOX = 'synthesis-inbox.md'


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
        self.undone = set()
        self.last_writer = {}
        try:
            for name in self.names:
                event = journal.read_event(db, name, identity)
                journal.check_displaced(db, event)
                if event['kind'] == 'edit':
                    for target in event['files']:
                        self.last_writer[target] = event['transactionId']
                    continue  # manual portrait edits are not learned proposals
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
    v2 = r.get('schemaVersion', 1) == learning.VERSION
    output = {'schemaVersion': r.get('schemaVersion', 1), 'requestHash': r['requestHash'], 'edits': r['edits']}
    args = dict(source=r['source'], model=r['model'], snapshotId=r['snapshotId'],
                output=json.dumps(output, ensure_ascii=False),
                targets=learning.wire_targets(r['targets']) if v2 else
                [{'documentId': 'portrait', 'sectionId': t} for t in r['targets']])
    if v2:
        args['schemaVersion'] = learning.VERSION
        if r.get('cards') is True:
            args['cards'] = True
    return args


def landing(root, snapshot, outcome):
    """The files an outcome changes, as (before, after) bytes, and the file identities they replace."""
    files, expected = {}, {}
    for document, (before, after) in outcome.changes.items():
        data = after.encode()
        if document == 'portrait':
            files['portrait'] = (snapshot.text.encode(), data)
            files['digest'] = (snapshot.stamp, (schema.digest(data) + '  portrait.md\n').encode())
            expected.update(portrait=snapshot.identities['portrait'], digest=snapshot.identities['digest'])
            continue
        files[document] = (None if before is None else before.encode(), data)
        expected[document] = snapshot.identities.get(document)
        if before is None:
            try:
                mkdir_at(root, journal.where(document)[0])
                os.fsync(root)
            except FileExistsError:
                pass
    return files, expected


def pending_facts(root, profile):
    """Facts of this profile waiting for review, by portrait section, read under the caller's store lock."""
    meta = require_native(root)
    with journal.state(root, False) as db:
        return facts.pending(History(db, meta['storeId']).proposals.values(), profile) if db is not None else {}


def pending_list(args):
    """The facts of a profile waiting for review, by portrait section: what a later fact may name in conflicts."""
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


def record_facts(args, targets, output_hash):
    """A facts run. The range's record holds landscape edits and the facts that save by themselves; each fact
    that waits for review gets a record of its own, so it can be approved or rejected alone. When nothing else
    is learned, the first waiting fact's record is the range's record (held: true), never an empty one."""
    with transaction(args, create=True) as (root, db, identity, _):
        history = History(db, identity)
        status, existing = history.match(args['source'])
        if status == 'overlap':
            conflict('The source overlaps a recorded range.')
        if existing:
            if (existing['snapshotId'] != args['snapshotId'] or existing['model'] != args['model']
                    or existing['outputHash'] != output_hash):
                conflict('A different submission already exists for this source range.')
            return dict(result(existing), **held(existing))
        checked = proposal.validated_facts(root, args, facts.pending(history.proposals.values(),
                                                                     args['source']['profileId']))
        snapshot, outcome = checked.snapshot, checked.outcome
        base = dict(kind='record', model=args['model'], snapshotId=snapshot.id, requestHash=snapshot.request_hash,
                    outputHash=output_hash, schemaVersion=learning.VERSION, suggestions=[], skipped=[], warnings=[],
                    **({'cards': True} if snapshot.cards else {}))
        waiting = checked.held
        alone = waiting and not (outcome.applied or checked.suggestions)
        for number, fact in enumerate(waiting):
            source = args['source'] if alone and number == 0 else fact_source(args['source'], 'fact', fact['message'])
            row = dict(base, proposalId=opaque(), source=source, edits=[fact['edit']],
                       targets=[['portrait', fact['sectionId']]])
            if source is not args['source'] and history.match(source)[1] is not None:
                row = history.match(source)[1]  # Recorded before an interruption: never twice.
            else:
                commit_record(root, db, identity, history, row)
            fact['proposalId'] = row['proposalId']
        if alone:
            event = history.latest[interval(args['source'])]
        else:
            event = dict(base, proposalId=opaque(), source=args['source'], targets=list(targets),
                         edits=outcome.applied, suggestions=checked.suggestions, skipped=outcome.skipped,
                         warnings=outcome.warnings)
            commit_record(root, db, identity, history, event)
        dropped = 0 if event['edits'] or alone else write_inbox(root, checked.suggestions, checked.known)
        return {'proposalId': event['proposalId'], 'status': 'pending', 'skipped': outcome.skipped,
                'warnings': outcome.warnings, 'suggestionsDropped': dropped, **held(event),
                **proposal.facts_reply(checked, event['proposalId'])}


def held(r):
    """{"held": true} for a record whose facts all wait for review: a host never approves it by itself."""
    return {'held': True} if facts.held_record(r) else {}


def remember(args):
    """Save each user message that starts with "remember this" as the person's exact words, without a model.
    entries: [{"source", "text"}], one per user message, each with a source of its own (one journal entry).
    A message saved before, even one undone since, is never saved again. With cards: true it becomes a card of
    the landscape it matches best, else of actionLandscape. What could not be saved comes back in unsaved, so the
    host can tell the agent; without cards it goes to the portrait."""
    import essence_content as content
    with_cards = args.get('cards', False)
    schema.require(type(with_cards) is bool)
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
            place = None
            if with_cards:
                match = content.best_landscape(root, span)
                action = args.get('actionLandscape')
                place = match[0] if match else action if action in content.ids(root, 'landscape') else None
                if place is None:
                    unsaved.append({'text': span, 'reason': 'no-landscape'})
                    continue
            target = {'documentId': place} if place else {'documentId': 'portrait', 'sectionId': facts.REMEMBER_SECTION}
            request = dict(source=source, model={'provider': 'essence', 'id': 'remember-this'}, schemaVersion=2,
                           targets=[target], **({'cards': True} if place else {}))
            snapshot = proposal.base(root, request, proposal.selected(request))
            if place:
                held = cards.parse(snapshot.files['cards:' + place[10:]])
                if any(c.text == span for c in held):
                    continue
                change = {'card': cards.remembered(span, held)}
            elif facts.duplicate(span, snapshot.target_text('portrait', facts.REMEMBER_SECTION)):
                continue
            else:
                change = {'append': span}
            snapshot.payload([{'role': 'user', 'text': entry['text']}])
            edit = {**target, 'reason': facts.REMEMBERED, **change,
                    'baseHash': learning.target_hash(snapshot.request_hash, target['documentId'],
                                                     target.get('sectionId'))}
            try:
                learning.checked_edits([edit], snapshot.targets, snapshot.request_hash, True, bool(place))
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
                         edits=[edit], suggestions=[], skipped=[], warnings=[], remembered=True,
                         **({'cards': True} if place else {}))
            commit_record(root, db, identity, history, event)
            approval = dict(kind='approve', transactionId=opaque(), proposalId=event['proposalId'])
            journal.commit(root, db, identity, history.names, approval, *landing(root, snapshot, outcome))
            history.names.append(approval['file'])
            event['status'] = 'approved'
            saved += 1
    return {'saved': saved, 'refused': refused, **({'unsaved': unsaved} if with_cards and unsaved else {})}


def record(args):
    with proposal.errors():
        schema.fields(args, (*proposal.COMMON, 'snapshotId', 'output'),
                      (*proposal.OPTIONAL, 'retryRejected', 'messages'))
        targets = proposal.selected(args)
        v2 = proposal.version(args) == learning.VERSION
        if proposal.facts_run(args) or 'messages' in args:
            schema.require(proposal.facts_run(args) and 'messages' in args and 'retryRejected' not in args)
            raw = args['output']
            schema.require(isinstance(raw, str) and 0 < len(schema.encoded(raw)) <= schema.MAX_OUTPUT)
            return record_facts(args, targets, schema.digest(schema.encoded(raw)))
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
                    or existing['targets'] != list(targets) or existing['outputHash'] != output_hash
                    or existing.get('schemaVersion', 1) != proposal.version(args)):
                conflict('A different submission already exists for this source range.')
            return result(existing)
        reply = {}
        if v2:
            snapshot, outcome, suggestions, known = proposal.validated_v2(root, args)
            edits = outcome.applied
            reply = dict(skipped=outcome.skipped, warnings=outcome.warnings)
            extra = dict(schemaVersion=learning.VERSION, suggestions=suggestions, **reply,
                         **({'cards': True} if snapshot.cards else {}))
            reply.update(proposal.asked(outcome))
        else:
            snapshot, edits, _ = proposal.validated(root, args)
            extra = {}
        event = dict(kind='record', proposalId=opaque(), model=args['model'], source=args['source'],
                     snapshotId=snapshot.id, requestHash=snapshot.request_hash, outputHash=output_hash,
                     targets=list(targets), edits=edits, **extra)
        with (nullcontext(db) if db is not None else journal.state(root, True)) as dest:
            journal.commit(root, dest, identity, history.names, event, {})
        if v2:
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
        if kind == 'approve' and facts.fact_record(r):
            # Learned facts apply to the portrait as it is now: a fact that waited for review still lands
            # after the changes saved meanwhile. A fact already there is not added twice.
            request = dict(source=r['source'], model=r['model'], schemaVersion=learning.VERSION,
                           targets=[{'documentId': 'portrait', 'sectionId': s}
                                    for s in dict.fromkeys(e['sectionId'] for e in r['edits'])])
            snapshot = proposal.base(root, request, proposal.selected(request))
            known = proposal.known_texts(root)
            edits = [e for e in r['edits']
                     if not facts.duplicate(e['append'], snapshot.target_text('portrait', e['sectionId']))]
            if not edits:
                conflict('These facts are already in memory.')
            _, after = learning.render(snapshot, edits, known).changes['portrait']
            data = after.encode()
            files['portrait'] = (snapshot.text.encode(), data)
            files['digest'] = (snapshot.stamp, (schema.digest(data) + '  portrait.md\n').encode())
            expected.update(portrait=snapshot.identities['portrait'], digest=snapshot.identities['digest'])
        elif kind == 'approve' and r.get('schemaVersion', 1) == learning.VERSION:
            snapshot, outcome, _, known = proposal.validated_v2(root, proposal_args(r))
            files, expected = landing(root, snapshot, outcome)
        elif kind == 'approve':
            snapshot, edits, after = proposal.validated(root, proposal_args(r))
            expected = snapshot.identities
            if edits:
                stamp = (schema.digest(after)+'  portrait.md\n').encode()
                files = {'portrait': (snapshot.text.encode(), after), 'digest': (snapshot.stamp, stamp)}
        event = dict(kind=kind, transactionId=opaque(), proposalId=r['proposalId'])
        journal.commit(root, db, identity, h.names, event, files, expected)
        if known is not None and r['edits']:
            write_inbox(root, r['suggestions'], known)
        return {'proposalId': r['proposalId'], 'status': terminal}


def listing(args, audit):
    with transaction(args) as (_, db, identity, _):
        offset, limit = args.get('offset', 0), args.get('limit', 20)
        schema.require(type(offset) is int and offset >= 0 and type(limit) is int and 1 <= limit <= 50)
        schema.ident(args['profileId'])
        h = History(db, identity)
        rows = h.decisions.values() if audit else h.proposals.values()
        page, skipped = [], 0
        for row in reversed(rows):
            r = h.proposals[row['proposalId']]
            if r['source']['profileId'] != args['profileId']:
                continue
            if skipped < offset:
                skipped += 1
                continue
            if len(page) == limit:
                return {'items': page, 'nextOffset': offset+limit}
            item = summary(r)
            if audit:
                item.update(kind=row['kind'], transactionId=row['transactionId'])
            page.append(item)
        return {'items': page, 'nextOffset': None}


def undo(args, preview):
    with transaction(args) as (root, db, identity, _):
        h = History(db, identity)
        tx = h.lookup(h.decisions, args['transactionId'])
        if tx['kind'] != 'approve' or not tx['files'] or tx['transactionId'] in h.undone:
            conflict('This transaction has no changes available to undo.')
        if any(h.last_writer[k] != tx['transactionId'] for k in tx['files']):
            conflict('A later transaction touched these files. Its changes cannot be undone by this transaction.')
        expected = {k: images[1] for k, images in tx['images'].items()}
        journal.check_roots(root, expected)
        files = {}
        for kind, pair in tx['files'].items():
            before, after = (journal.load_blob(db, key, kind) for key in pair)
            files[kind] = (after, before)
        if preview:
            return {'transactionId': args['transactionId'], 'changes': changes(h.proposals[tx['proposalId']], True)}
        event = dict(kind='undo', transactionId=opaque(), proposalId=tx['proposalId'], undoOf=tx['transactionId'])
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
    'history.list': operation(lambda a: listing(a, True), ('profileId',), PAGE),
    'history.previewUndo': operation(lambda a: undo(a, True), TID),
    'history.undo': operation(lambda a: undo(a, False), TID),
}
CAPABILITIES = {'proposal': 1, 'history': 1}
