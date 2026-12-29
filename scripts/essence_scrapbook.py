"""Loose notes, kept until the host has sorted them. No other operation reads this file.

The whole file is replaced on every change and never goes through the journal, so a removed text is gone
from the store and a note is never half written."""
import datetime
import json
import os
import re
import uuid

import essence_store as store


FILE = 'scrapbook.jsonl'
TEMP = '.scrapbook-new'  # One fixed name: the next change removes what an interrupted one left.
FILE_LIMIT = 16 * 1024 * 1024
PAGE, PAGE_BYTES = 32, 1_000_000  # A reply must fit the wire limit of 1 MiB.
NOTE_ID = re.compile(r'[0-9a-f]{32}\Z')
CAPABILITIES = {'scrapbook': 1}


def require(condition, message):
    if not condition:
        raise store.StoreError('invalid_request', message)


def session(value):
    require(isinstance(value, str) and value.strip() and value.isprintable() and len(value) <= 256,
            'Supply a session ID of at most 256 printable characters.')
    return value


def read(root):
    """Every note with its line in the file, oldest first."""
    try:
        lines = store.read_at(root, FILE, FILE_LIMIT).splitlines(keepends=True)
    except FileNotFoundError:
        return []
    try:
        return [({k: note[k] for k in ('id', 'sessionId', 'time', 'text')}, line)
                for line in lines for note in [json.loads(line)]]
    except (ValueError, KeyError, TypeError):
        store.unsafe(FILE, 'a line is not a note')


def clean(root):
    try:
        os.unlink(TEMP, dir_fd=root)
    except FileNotFoundError:
        pass


def write(root, lines):
    store.new_file(root, TEMP, b''.join(lines))
    os.replace(TEMP, FILE, src_dir_fd=root, dst_dir_fd=root)
    os.fsync(root)


def add(args):
    text = args['text']
    require(isinstance(text, str) and text.strip() and len(text) <= 16384 and '\x00' not in text
            and not any(0xd800 <= ord(c) <= 0xdfff for c in text),
            'Supply a nonempty Unicode note of at most 16384 characters.')
    note = {'id': uuid.uuid4().hex, 'sessionId': session(args['sessionId']), 'time': '', 'text': text}
    with store.open_store(args['path'], exclusive=True) as root:
        store.require_native(root)
        clean(root)
        note['time'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        lines = [line for _, line in read(root)]
        lines.append(json.dumps(note, separators=(',', ':')).encode('ascii') + b'\n')
        if sum(map(len, lines)) > FILE_LIMIT:
            store.conflict('The scrapbook is full. Sort its notes before adding another.')
        write(root, lines)
    return {'id': note['id']}


def listing(args):
    start = args.get('cursor', 0)
    require(type(start) is int and start >= 0, 'Supply a cursor from an earlier page.')
    wanted = session(args['sessionId']) if 'sessionId' in args else None
    with store.open_store(args['path']) as root:
        store.require_native(root)
        notes = [n for n in read(root) if wanted is None or n[0]['sessionId'] == wanted]
    items, size = [], 0
    for note, line in notes[start:start + PAGE]:
        size += len(line)
        if size > PAGE_BYTES:
            break
        items.append(note)
    end = start + len(items)
    return {'items': items, 'nextCursor': end if end < len(notes) else None}


def remove(args):
    ids = args['ids']
    require(isinstance(ids, list) and all(isinstance(i, str) and NOTE_ID.match(i) for i in ids),
            'Supply a list of note IDs.')
    gone = set(ids)
    with store.open_store(args['path'], exclusive=True) as root:
        store.require_native(root)
        clean(root)
        notes = read(root)
        kept = [line for note, line in notes if note['id'] not in gone]
        if len(kept) < len(notes):
            write(root, kept)
        else:
            os.fsync(root)  # An earlier remove may have stopped between the swap and its sync.
    return {'removed': len(notes) - len(kept)}


OPERATIONS = {'scrapbook.add': add, 'scrapbook.list': listing, 'scrapbook.remove': remove}
REQUIRED = {'scrapbook.add': {'path', 'sessionId', 'text'}, 'scrapbook.list': {'path'},
            'scrapbook.remove': {'path', 'ids'}}
OPTIONAL = {'scrapbook.list': {'sessionId', 'cursor'}}
