"""Source-only receipts for explicit notes written to a host's own memory store."""
import json
import os

import essence_proposal_schema as schema
import essence_store as store
from essence_changes import operation

NAME = '.essence-host-memory-receipts.jsonl'
LIMIT = 4 * 1024 * 1024
OUTCOMES = ('saved', 'proposed')


def load(root):
    try:
        data = store.read_at(root, NAME, LIMIT)
    except FileNotFoundError:
        return []
    if data and not data.endswith(b'\n'):
        store.unsafe()
    try:
        entries = []
        for line in data.splitlines():
            entry = schema.load_json(line)
            schema.fields(entry, ('source', 'outcome'))
            schema.source(entry['source'])
            schema.require(entry['outcome'] in OUTCOMES)
            entries.append(entry)
        return entries
    except schema.Invalid:
        store.unsafe()


def record(args):
    source, outcome = args['source'], args['outcome']
    schema.source(source)
    schema.require(outcome in OUTCOMES)
    entry = {'source': source, 'outcome': outcome}
    data = (json.dumps(entry, ensure_ascii=True, separators=(',', ':')) + '\n').encode('ascii')
    with store.open_store(args['path'], exclusive=True) as root:
        store.require_native(root)
        if entry not in load(root):
            with store.fd_at(root, NAME, os.O_WRONLY | os.O_CREAT | os.O_APPEND) as fd:
                if store.private_file(fd, LIMIT).st_size + len(data) > LIMIT:
                    store.conflict('The host receipt journal is full.')
                store.write_bytes(fd, data)
            os.fsync(root)
    return entry


def listing(args):
    offset = args.get('offset', 0)
    schema.ident(args['profileId'])
    schema.require(type(offset) is int and offset >= 0)
    with store.open_store(args['path']) as root:
        store.require_native(root)
        entries = [entry for entry in reversed(load(root)) if entry['source']['profileId'] == args['profileId']]
    return {'items': entries[offset:offset + 8], 'nextOffset': offset + 8 if offset + 8 < len(entries) else None}


OPERATIONS = {
    'learning.recordHostReceipt': operation(record, ('source', 'outcome')),
    'learning.hostReceipts': operation(listing, ('profileId',), ('offset',)),
}
