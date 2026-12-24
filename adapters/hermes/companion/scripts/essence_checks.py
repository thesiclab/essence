"""Native declarative checks. Legacy hook settings and counters are never modified."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import signal
import time
import uuid

import essence_hooks as hooks
import essence_store as store

PACKAGE = Path(__file__).resolve().parents[1]
EXAMPLES = PACKAGE / 'examples' / 'checks-example.json'
HOOK = PACKAGE / 'hooks' / 'essence-check.py'
SWITCHES = '.essence-check-switches.json'
LIMIT = 128 * 1024
RULE_LIMIT = 64
RULE_ID = re.compile(r'[A-Za-z0-9_.:-]{1,128}\Z')


def _id(value):
    return isinstance(value, str) and RULE_ID.fullmatch(value)


def _text(value, limit):
    return isinstance(value, str) and len(value) <= limit and not any(0xd800 <= ord(c) <= 0xdfff for c in value)


def _invalid():
    raise store.StoreError('invalid_request', 'Supply valid check IDs, text and settings.')


def _object(raw):
    try:
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=store.unique_fields)
    except (ValueError, RecursionError):
        store.unsafe()
    if not isinstance(obj, dict):
        store.unsafe()
    return obj


def _settings(root):
    try:
        definitions = store.read_at(root, 'checks.json', LIMIT)
        default = True  # legacy rules are active unless expressly switched off
    except FileNotFoundError:
        definitions = EXAMPLES.read_bytes()
        default = False
    try:
        states = store.read_at(root, SWITCHES, LIMIT)
    except FileNotFoundError:
        states = b'{}'
    enabled = _object(states)
    if not all(_id(k) and type(v) is bool for k, v in enabled.items()):
        store.unsafe()
    entries = _object(definitions).get('rules')
    if not isinstance(entries, list) or len(entries) > RULE_LIMIT:
        store.unsafe()
    rules = {}
    for rule in entries:
        if not isinstance(rule, dict) or not _id(rule.get('id')) or not rule.get('break'):
            continue
        if not all(_text(rule.get(k, ''), 2048) for k in ('break', 'fine_if_person_said', 'reason')):
            continue
        try:
            re.compile(rule['break'], re.I)
            if rule.get('fine_if_person_said'):
                re.compile(rule['fine_if_person_said'], re.I)
        except (re.error, RecursionError, OverflowError):
            continue
        key = rule['id']
        if key in rules:
            store.unsafe()
        active = enabled.get(key, rule.get('enabled', default)) is True
        reason = rule.get('reason') or "Your reply broke the rule '{id}' ({hit}). Own it in one line and correct it."
        public = {'id': key, 'enabled': active, 'reason': reason}
        examples = rule.get('examples')
        if isinstance(examples, list):
            public['examples'] = [s for s in examples[:4] if _text(s, 256)]
        rules[key] = (rule, public)
    # Shipped hooks follow the person's own rules; a rule of theirs with the same ID replaces the shipped one.
    for key in hooks.SHIPPED:
        if key not in rules:
            rules[key] = (None, hooks.public(key, enabled.get(key, True) is True))
    # Definition and switch changes both invalidate an open editor, including
    # installing the example file verbatim (different native default).
    digest = hashlib.sha256(bytes([default]) + hashlib.sha256(definitions).digest() + states).hexdigest()
    return rules, enabled, digest


def _read(root, path):
    if store.read_meta(root) is None:
        if store.inspect_fd(root, path)['kind'] != 'legacy':
            raise store.StoreError('not_store', 'Select an existing Essence store.')
    else:
        store.require_native(root)
    return _settings(root)


def list_rules(args):
    with store.open_store(args['path']) as root:
        rules, _, digest = _read(root, args['path'])
    return {'rules': [public for _, public in rules.values()], 'baseHash': digest}


def set_rule(args):
    key, value, base = args['id'], args['enabled'], args['baseHash']
    if not _id(key) or type(value) is not bool or not isinstance(base, str) or not re.fullmatch('[0-9a-f]{64}', base):
        _invalid()
    with store.open_store(args['path'], exclusive=True) as root:
        store.require_native(root)
        rules, switches, digest = _settings(root)
        if digest != base:
            store.conflict('Check definitions or switches changed. Reload before editing.')
        if key not in rules:
            _invalid()
        if rules[key][1]['enabled'] != value:
            # Prune switches for removed IDs when the person next changes a rule.
            switches = {k: v for k, v in switches.items() if k in rules}
            switches[key] = value
            temp = '.essence-switches-' + uuid.uuid4().hex
            try:
                store.new_file(root, temp, store.encode(switches))
                os.replace(temp, SWITCHES, src_dir_fd=root, dst_dir_fd=root)
                os.fsync(root)
            finally:
                try:
                    os.unlink(temp, dir_fd=root)
                except FileNotFoundError:
                    pass
            _, _, digest = _settings(root)
    return {'id': key, 'enabled': value, 'baseHash': digest}


class _Expired(Exception):
    pass


def _expire(signum, frame):
    raise _Expired()


def _facts(args):
    facts = args.get('facts', {})
    if not isinstance(facts, dict) or len(store.encode(facts)) > 16384:
        _invalid()
    return facts


def evaluate(args):
    ids, reply, user = args['enabledIds'], args['reply'], args['userText']
    facts = _facts(args)
    if (not isinstance(ids, list) or len(ids) > RULE_LIMIT + len(hooks.SHIPPED) or not all(_id(k) for k in ids)
            or not _text(reply, 65536) or not _text(user, 65536)):
        _invalid()
    if not ids:
        store.parts(args['path'])
        return {'fired': None}  # master off: no rule or store reads
    with store.open_store(args['path']) as root:
        rules, _, _ = _read(root, args['path'])
    selected = set(ids)
    hook = runpy.run_path(str(HOOK))
    said = hook['spoken'](reply)
    # One isolated protocol invocation runs on the main thread on Linux/macOS.
    # Keep legacy regex and quote semantics; one slow pattern cannot hold the turn.
    deadline = time.monotonic() + 0.4
    previous = signal.signal(signal.SIGALRM, _expire)
    try:
        for key, (rule, public) in rules.items():
            if key not in selected or not public['enabled']:
                continue
            if rule is None:
                if public['kind'] == 'reply' and (hit := hooks.SHIPPED[key]['judge'](said, facts, reply)):
                    return {'fired': {'id': key, 'reason': hooks.reason(key, hit)}}
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                signal.setitimer(signal.ITIMER_REAL, min(remaining, 0.05))
                matched, hit = hook['judge_spoken'](said, user, [rule])
            except (_Expired, re.error, RecursionError, OverflowError):
                continue
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
            if matched:
                reason = public['reason'].replace('{hit}', repr(hit[:256])).replace('{id}', key)
                return {'fired': {'id': key, 'reason': reason}}
    finally:
        signal.signal(signal.SIGALRM, previous)
    return {'fired': None}


def evaluate_action(args):
    """One shipped action hook against the facts of an action the agent is about to take."""
    key = args['id']
    facts = _facts(args)
    if key not in hooks.SHIPPED or hooks.SHIPPED[key]['kind'] != 'action':
        _invalid()
    with store.open_store(args['path']) as root:
        rules, _, _ = _read(root, args['path'])
        rule, public = rules.get(key, (None, None))
        if rule is not None or not public or not public['enabled']:
            return {'fired': None}
        hit = hooks.SHIPPED[key]['judge'](facts, root)
    return {'fired': {'id': key, 'reason': hooks.reason(key, hit, args['path'])} if hit else None}
