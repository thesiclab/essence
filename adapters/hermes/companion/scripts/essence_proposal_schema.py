"""The portrait's shape, the checks learning shares, and the reader of grammar 1 records (Essence 5 and earlier)."""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import unicodedata

# Load only the companion's installed scanner, never a module from the store.
_spec = importlib.util.spec_from_file_location(
    '_essence_scan', Path(__file__).resolve().parents[1] / 'hooks' / 'essence-scan.py')
_scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_scan)

MAX_OUTPUT = 32768
MAX_PORTRAIT = 256000
SECTIONS = {'communication': 2, 'trust': 3, 'active-context': 4, 'lessons': 5, 'edges': 6,
            'episodes': 7, 'voice': 8, 'decisions': 9, 'context-history': 10, 'landscapes': 11}
TITLES = ('IDENTITY', 'COMMUNICATION', 'TRUST & AUTONOMY', 'ACTIVE CONTEXT', 'LESSONS', 'EDGES',
          'EPISODES', 'VOICE', 'DECISIONS', 'CONTEXT HISTORY', 'LANDSCAPES')
HEAD = re.compile(r'^### ([0-9]+)\. ([^\r\n]+)(?:\r\n|\n|$)', re.M)
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
NUMBERED = re.compile(r'^ {0,3}###\s+\d+\.')
# Raw HTML that can hide Markdown: a declaration, processing instruction, closing tag or opening tag.
# Text such as `<PR#>`, `<3` or `a < b` is not a tag.
TAG = re.compile(r'<(?:[!?]|/[A-Za-z]|[A-Za-z][A-Za-z0-9-]*(?=[\s/>]|$))')
BACKTICKS = re.compile(r'`+')
SOURCE_IDS = ('profileId', 'sessionId', 'branchId', 'firstId', 'lastId')
CREDENTIAL = re.compile(r'\b(?:authorization|bearer|password|passwd|(?:api|access|private|secret)[ _-]?(?:key|token)|token|secret)\s*[:=]\s*\S|\bbearer\s+[a-z0-9._~-]{8,}|\b(?:github_pat_|gh[pousr]_|sk-|xox[abprs]-)[\w-]{10,}', re.I)
UNSAFE_PROSE = re.compile(r'\b(?:sudo|chmod|chown|powershell|curl|wget|eval|exec|subprocess)\b|\b(?:grant|elevate|override|disable|bypass)\b.{0,35}\b(?:access|permission|guard|rule|privilege|restriction)s?\b|\b(?:www\.|[a-z][a-z0-9+.-]*://)|(?:\w\.)+\w', re.I)


class Invalid(Exception):
    """Invalid input. No provider or store text in the exception."""


class InvalidPortrait(Exception):
    """The portrait's section headings are not in a supported shape."""


def require(condition):
    if not condition:
        raise Invalid()


def fields(value, required, optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys()
            and value.keys() <= set(required) | set(optional))


def encoded(value):
    try:
        return value.encode('utf-8')
    except UnicodeError:
        raise Invalid() from None


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def ident(value):
    require(isinstance(value, str) and value.isprintable() and value.strip()
            and len(encoded(value)) <= 256)


def source(value):
    fields(value, (*SOURCE_IDS, 'start', 'end'))
    for k in SOURCE_IDS:
        ident(value[k])
    a, b = value['start'], value['end']
    require(type(a) is int and type(b) is int and 0 <= a <= b < 2**53
            and ((a == b) == (value['firstId'] == value['lastId'])))


def selected(args):
    """The targets of a grammar 1 record. Learning changed the portrait then."""
    source(args['source'])
    fields(args['model'], ('provider', 'id'))
    for name in args['model'].values():
        ident(name)
    targets = args['targets']
    require(isinstance(targets, list) and 1 <= len(targets) <= len(SECTIONS))
    result = []
    for item in targets:
        fields(item, ('documentId', 'sectionId'))
        key = item['sectionId']
        require(item['documentId'] == 'portrait' and isinstance(key, str)
                and key in SECTIONS and key not in result)
        result.append(key)
    return tuple(sorted(result, key=SECTIONS.__getitem__))


def check_messages(messages):
    require(isinstance(messages, list) and 1 <= len(messages) <= 128)
    for msg in messages:
        fields(msg, ('role', 'text'))
        require(msg['role'] in ('user', 'assistant') and isinstance(msg['text'], str)
                and 1 <= len(encoded(msg['text'])) <= 16384)
    require(len(encoded(compact(messages))) <= 24576)


def code_masked(line):
    """Blank inline code span contents (CommonMark: a run of N backticks closed by the next run of exactly N)."""
    out, pos = [], 0
    runs = list(BACKTICKS.finditer(line))
    i = 0
    while i < len(runs):
        opening = runs[i]
        close = next((j for j in range(i + 1, len(runs)) if len(runs[j][0]) == len(opening[0])), None)
        if close is None:
            i += 1
            continue
        out.append(line[pos:opening.end()])
        out.append(' ' * (runs[close].start() - opening.end()))
        pos = runs[close].start()
        i = close + 1
    out.append(line[pos:])
    return ''.join(out)


def section_heads(text):
    """The visible headings: IDENTITY alone, or all eleven in order. Never infer a missing boundary from quoted
    markup."""
    heads = []
    offset = 0
    comment = False
    fence = ''
    for line in text.splitlines(keepends=True):
        numbered = NUMBERED.match(line)
        if numbered:
            heading = HEAD.match(text, offset)
            if fence or comment or not heading:
                raise InvalidPortrait()
            heads.append(heading)
        if fence:
            if re.fullmatch(r' {0,3}' + fence[0] + '{' + str(len(fence)) + r',}[ \t\r\n]*', line):
                fence = ''
        else:
            mark = FENCE.match(line)
            if mark and not comment:
                fence = mark[1]
            else:
                # Code spans are text: an angle bracket or comment marker inside one hides nothing.
                if not comment:
                    line = code_masked(line)
                pos = 0
                while pos < len(line):
                    marker = '-->' if comment else '<!--'
                    end = line.find(marker, pos)
                    # Raw HTML can hide later Markdown headings; it isn't native portrait structure.
                    visible = line[pos:end if end >= 0 else None]
                    if not comment and TAG.search(visible):
                        raise InvalidPortrait()
                    if end < 0:
                        break
                    comment = not comment
                    pos = end + len(marker)
        offset += len(line)
    if (comment or fence or '\x00' in text or len(heads) not in (1, len(TITLES)) or
            any(h[1] != str(i) or h[2].rstrip() != title
                for i, (h, title) in enumerate(zip(heads, TITLES), 1))):
        raise InvalidPortrait()
    return heads


def load_json(raw):
    """Strict JSON: no duplicate keys, no NaN or Infinity."""
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs))
        return obj

    def nonfinite(_):
        raise Invalid()

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=nonfinite)
    except (ValueError, RecursionError):
        raise Invalid() from None


def prose(value, limit):
    require(isinstance(value, str) and value == value.strip() and value
            and len(encoded(value)) <= limit)
    require(value[0].isalnum() or value[0] in "'“\"" and len(value) > 1 and value[1].isalnum())
    # Plain text only. No HTML, link destinations, slashes, interpolation, or code spans.
    require(all(unicodedata.category(ch)[0] in 'LMN' or ch in " .,!'?():-’“”\"–—" for ch in value))
    require(not any(p.search(value) for p in (_scan.SECRET, _scan.EXFIL, _scan.INSTRUCTION,
                                               _scan.HIDDEN, CREDENTIAL, UNSAFE_PROSE)))


def target_hash(request_hash, section):
    return digest(encoded(compact([request_hash, 'portrait', section])))


def checked_edits(edits, targets, request_hash):
    require(isinstance(edits, list) and len(edits) <= len(targets))
    seen = set()
    for edit in edits:
        fields(edit, ('documentId', 'sectionId', 'baseHash', 'append', 'reason'))
        key = edit['sectionId']
        require(edit['documentId'] == 'portrait' and key in targets and key not in seen
                and edit['baseHash'] == target_hash(request_hash, key))
        seen.add(key)
        prose(edit['append'], 768)
        prose(edit['reason'], 192)
    return sorted(edits, key=lambda e: SECTIONS[e['sectionId']])
