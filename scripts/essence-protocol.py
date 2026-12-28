"""Invoke with python3 -I <absolute installed entry>. One request, then EOF."""
import errno
import json
from pathlib import Path
import re
import sys

# Isolated mode removes the script directory. Trust only our installed siblings;
# never discover a handler in the selected store, current directory or PATH.
SCRIPTS = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))
import essence_store as store
import essence_proposal as proposal
import essence_changes as changes
import essence_checks as checks
import essence_receipts as receipts
import essence_sketch as sketch
import essence_content as content
import essence_landscapes as landscapes
import essence_scrapbook as scrapbook

LIMIT = 1024 * 1024
CAPABILITIES = {'store': 1, 'sketch': 1, 'check': 1, 'hooks': 1, **proposal.CAPABILITIES, **changes.CAPABILITIES, **content.CAPABILITIES,
                **landscapes.CAPABILITIES, **scrapbook.CAPABILITIES}


def describe(args):
    store.runtime()
    try:
        with (SCRIPTS.parent / 'package.json').open(encoding='utf-8') as file:
            manifest = json.load(file)
        version = manifest.get('version') if isinstance(manifest, dict) else None
        if not isinstance(version, str) or not version or len(version) > 128:
            raise ValueError()
    except FileNotFoundError:
        if not (SCRIPTS.parent / '.git').exists():
            raise store.StoreError('unavailable', 'Reinstall the companion with its package manifest.')
        version = '0.0.0-development'
    except ValueError:
        raise store.StoreError('unavailable', 'Reinstall the companion with a valid package manifest.')
    return {'packageVersion': version, 'protocol': {'major': 1, 'minor': 1},
            'storeFormats': {'read': [0, 1], 'write': [1]}, 'capabilities': CAPABILITIES}


OPERATIONS = {
    'describe': describe,
    'store.inspect': store.inspect,
    'store.create': store.create,
    'store.migrate': store.migrate,
    'store.undoMigration': store.undo,
    **proposal.OPERATIONS,
    **changes.OPERATIONS,
    **receipts.OPERATIONS,
    **content.OPERATIONS,
    **landscapes.OPERATIONS,
    **scrapbook.OPERATIONS,
    'sketch.append': sketch.append,
    'check.list': checks.list_rules,
    'check.set': checks.set_rule,
    'check.evaluate': checks.evaluate,
    'hook.evaluate': checks.evaluate_action,
}
FIELDS = {'describe': set(), 'store.inspect': {'path'}, 'store.create': {'path', 'scope'},
          'store.migrate': {'path', 'fromFormat'}, 'store.undoMigration': {'path', 'migrationId'},
          'sketch.append': {'path', 'text'}, 'check.list': {'path'},
          'check.set': {'path', 'id', 'enabled', 'baseHash'},
          'check.evaluate': {'path', 'enabledIds', 'reply', 'userText'}, 'hook.evaluate': {'path', 'id', 'facts'}}
FIELDS.update(content.REQUIRED)
FIELDS.update(scrapbook.REQUIRED)
OPTIONAL = {**content.OPTIONAL, **scrapbook.OPTIONAL, 'check.evaluate': {'facts'}}


def invalid():
    raise store.StoreError('invalid_request', 'Send one valid protocol request.')


def object_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            invalid()
        obj[key] = value
    return obj


def reply(raw):
    notices = {}
    token = store.repairs.set(notices)
    try:
        response = dispatch(raw)
    finally:
        store.repairs.reset(token)
    if notices:
        response['warnings'] = list(notices.values())
    return response


def dispatch(raw):
    rid, extra = None, {}
    try:
        if len(raw) > LIMIT:
            invalid()
        try:
            q = json.loads(raw.decode('utf-8'), object_pairs_hook=object_pairs, parse_constant=lambda _: invalid())
        except (ValueError, RecursionError):
            invalid()
        if not isinstance(q, dict) or not isinstance(q.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', q['id']):
            invalid()
        rid = q['id']
        if type(q.get('v')) is not int:
            invalid()
        if q['v'] != 1:
            raise store.StoreError('unsupported_protocol', 'This engine supports protocol major 1.')
        op, args = q.get('op'), q.get('args')
        if not isinstance(op, str) or not isinstance(args, dict):
            invalid()
        if op not in OPERATIONS:
            raise store.StoreError('unknown_operation', 'Use an operation advertised by this engine.')
        if op in FIELDS:
            required = FIELDS[op]
            if not required <= args.keys() <= required | OPTIONAL.get(op, set()):
                invalid()
        result = OPERATIONS[op](args)
        return {'v': 1, 'id': rid, 'ok': True, 'result': result}
    except store.StoreError as exc:
        code, message = exc.code, str(exc)
        extra = {'newHosts': exc.new_hosts} if exc.new_hosts else {}
    except OSError as exc:
        if exc.errno in (errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):
            code, message = 'unavailable', 'This filesystem lacks a required native store operation.'
        else:
            code, message = 'io_error', 'Could not access the selected store. Check the path and permissions.'
    return {'v': 1, 'id': rid, 'ok': False, 'error': {'code': code, 'message': message, **extra}}


def main():
    response = reply(sys.stdin.buffer.read(LIMIT + 1))
    encoded = json.dumps(response, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii') + b'\n'
    if len(encoded) > LIMIT:
        encoded = json.dumps({'v': 1, 'id': response['id'], 'ok': False, 'error': {
            'code': 'io_error', 'message': 'The result exceeds the wire limit.'}}).encode('ascii') + b'\n'
    sys.stdout.buffer.write(encoded)


if __name__ == '__main__':
    main()
