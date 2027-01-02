"""landscape.check: read-only rules that keep a landscape a current picture, not a history log.

triggers      the landscape has a Triggers: line with a value.
last-updated  a Last updated: YYYY-MM-DD line exists and is not older than the newest date elsewhere in
              the file that is not in the future.
one-state     at most one line per thread label (up to three capitalised words or ids, then STATE, STATUS
              or BLOCKED). Fenced code is skipped.
line-length   no line over 600 characters. Fenced code is skipped.
brush-rules   with brush-rules.json in the store: a landscape that mentions a rule's words names one of its
              brushes on its Brushes line, and those brushes keep the rule's marker.

The shipped brush-rules hook runs the same rules on the page an edit changed, and one more:
brushes       the landscape has a Brushes line with a value.
"""
import datetime
import importlib.util
import json
from pathlib import Path
import re

import essence_content as content
import essence_store as store

# Load only the companion's installed brush-rules module, never a module from the store.
_spec = importlib.util.spec_from_file_location(
    '_essence_brush_rules', Path(__file__).resolve().parents[1] / 'hooks' / 'essence-brush-rules.py')
_brush = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_brush)

CAPABILITIES = {'landscapeCheck': 1}
RULES_FILE = 'brush-rules.json'
MAX_LINE = 600
DATE = re.compile(r'(?<![0-9])([0-9]{4})-([0-9]{2})-([0-9]{2})(?![0-9])')
LEAD = re.compile(r'^\s*(?:[-*+]|[0-9]+[.)])\s+')
LAST = re.compile(r'Last updated\s*:\s*(\S*)', re.I)
LABEL = re.compile(r'((?:[A-Z0-9][A-Z0-9#./_-]*\s+){0,3}?)(STATE|STATUS|BLOCKED)(?=[\s:(,.]|$)')
FENCE = re.compile(r'^\s*(```|~~~)')


def bare(line):
    """The line without a leading list marker and without emphasis marks."""
    text = LEAD.sub('', line, count=1).lstrip().lstrip('*_')
    return text.replace('**', '')


def day(match):
    try:
        return datetime.date(*map(int, match.groups()))
    except ValueError:
        return None


def problem(document, rule, message, number=None):
    item = {'documentId': document, 'rule': rule, 'message': message}
    if number is not None:
        item['line'] = number
    return item


def drift(document, text, today):
    lines = text.splitlines()
    code, fenced = [], False
    for item in lines:
        opening = bool(FENCE.match(item))
        code.append(fenced or opening)
        fenced ^= opening
    visible = list(_brush.visible_lines(text))
    found = []
    if not any(re.match(r'Triggers:[ \t]*\S', bare(item)) for item in visible):
        found.append(problem(document, 'triggers', 'No Triggers: line. Add one near the top with the words that '
                                                   'should bring this landscape into a session.'))
    stamp = next(((n, m) for n, m in ((n, LAST.match(bare(x))) for n, x in enumerate(visible, 1)) if m), None)
    newest = None
    for n, item in enumerate(visible, 1):
        if stamp and n == stamp[0]:
            continue
        for match in DATE.finditer(item):
            date = day(match)
            if date and date <= today and (newest is None or date > newest[1]):
                newest = (n, date)
    if stamp is None:
        found.append(problem(document, 'last-updated', 'No Last updated: YYYY-MM-DD line. Add one under the title.'))
    else:
        date = DATE.fullmatch(stamp[1][1])
        date = date and day(date)
        if date is None:
            found.append(problem(document, 'last-updated', 'Last updated has no YYYY-MM-DD date.', stamp[0]))
        elif newest and date < newest[1]:
            found.append(problem(document, 'last-updated',
                                 f'Last updated {date} is older than line {newest[0]} ({newest[1]}).', stamp[0]))
    labels = {}
    for n, item in enumerate(lines, 1):
        if not code[n - 1] and (match := LABEL.match(bare(item))):
            labels.setdefault(' '.join((match[1] + match[2]).split()), []).append(n)
    for label, numbers in labels.items():
        if len(numbers) > 1:
            found.append(problem(document, 'one-state', f'{len(numbers)} {label} lines; keep only the current one.',
                                 numbers[-1]))
    for n, item in enumerate(lines, 1):
        if not code[n - 1] and len(item) > MAX_LINE:
            found.append(problem(document, 'line-length', f'{len(item)} characters; the limit is {MAX_LINE}. '
                                                          'Split it, one fact per line.', n))
    return found


def brushes(document, text, rules, brush_text):
    found, listed = [], _brush.brushes_lines(text)
    for rule in rules:
        mention = _brush.first_mention(text, rule)
        if not mention:
            continue
        if not any(_brush.lists_brush(listed, b) for b in rule['brushes']):
            found.append(problem(document, 'brush-rules',
                                 f"Mentions {rule['platform']} but its Brushes line names none of: "
                                 f"{', '.join(rule['brushes'])}.", mention[0]))
        for name in rule['brushes']:
            body = brush_text(name)
            if body is None:
                found.append(problem(document, 'brush-rules', f"Rule {rule['name']} names a missing brush: {name}."))
            elif rule['marker'] not in body:
                found.append(problem(document, 'brush-rules', f"Brush {name} lost its rule: {rule['title']}."))
    return found


class Store:
    """Read helpers on an open store descriptor; every read stays inside the store."""

    def __init__(self, root):
        self.root = root
        self.cache = {}

    def text(self, identifier):
        if identifier not in self.cache:
            try:
                self.cache[identifier] = content.read_bytes(self.root, identifier).decode('utf-8', 'replace')
            except (FileNotFoundError, store.StoreError):
                self.cache[identifier] = None
        return self.cache[identifier]

    def rules(self):
        try:
            raw = store.read_at(self.root, RULES_FILE, 256 * 1024)
        except FileNotFoundError:
            return [], []
        try:
            return _brush.parse_rules(json.loads(raw.decode('utf-8')), RULES_FILE), []
        except (ValueError, _brush.RulesError) as e:
            return [], [problem(None, 'brush-rules', str(e))]

    def edited(self, document, written=None):
        """Problems on the page an edit just changed. A long line counts only when it is in `written`, the lines
        the edit wrote."""
        text = self.text(document)
        if text is None or document == 'landscape:INDEX':
            return []
        lines = text.splitlines()
        wrote = set(written.splitlines()) if isinstance(written, str) else ()
        found = [p for p in drift(document, text, datetime.date.today())
                 if p['rule'] != 'line-length' or lines[p['line'] - 1] in wrote]
        if not _brush.brushes_lines(text):
            found.append(problem(document, 'brushes', 'No Brushes line. Add "- Brushes: " with its brush names, '
                                                      'or none.'))
        return found

    def check(self, documents, today=None):
        today = today or datetime.date.today()
        rules, found = self.rules()
        for document in documents:
            text = self.text(document)
            if text is None:
                continue
            found += drift(document, text, today)
            found += brushes(document, text, rules, lambda name: self.text('brush:' + name))
        return found


def check(args):
    store_fields(args)
    with content.reading(args['path']) as root:
        documents = [args['documentId']] if 'documentId' in args else content.ids(root, 'landscape')
        return {'problems': Store(root).check(documents)}


def store_fields(args):
    if not args.keys() <= {'path', 'documentId'} or 'path' not in args:
        content.invalid()
    if 'documentId' in args:
        identifier = args['documentId']
        if content.split_id(identifier)[0] != 'landscape':
            content.invalid()


OPERATIONS = {'landscape.check': check}
