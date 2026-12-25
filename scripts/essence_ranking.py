"""Which landscape a message is about: a graded ranking by trigger words, and a shortlist for a model to choose from.

A trigger counts by its grade (a name, a phrase, a plain word, an everyday word), by where it stands in the message
(typed, quoted, in a link or path, pasted) and by how much of its use belongs to that page. Pure text code; the
callers read the files.
"""
import hashlib
import json
import re

from essence_cards import spaced
from essence_pages import TRIGGER_LINE

GRADES = {'name': 2, 'phrase': 1.5, 'plain': 1, 'everyday': 0}
KINDS = {'typed': 1, 'quoted': 0.5, 'link': 0.5, 'pasted': 0.5}
FLOOR = 0.3  # A page with fewer points is not shown.
FADE = 0.7   # What an earlier message was about counts this much less with each later message,
GONE = 0.05  # and nothing once it is down to this.
SIZE = 6
COUNTS_BYTES = 256 * 1024

NAME = re.compile(r'\d|(?<!^)[A-Z_]|^[A-Z][a-z]')
LINK = re.compile(r'https?://\S+|(?<![\w.])(?:~|\.{0,2})/[\w.@~-]+(?:/[\w.@~-]*)+|(?<![\w-])[\w-]+@[\d.]+\S*'
                  r'|(?<![\w-])[\w-]+/[\w-]+#\d+|\b[a-z]+://\S+')
OUTPUT = re.compile(r'^\S+@\S+:\S*[#$]|^\s*[│├└┌╭╰┃✓✗✔]|^\s*\|--|^\s*(error|warning|fatal|traceback|npm (err|warn))\b.*[:.]'
                    r'|\S {3,}\S+ {2,}\S|^\S+: (command not found|No such file)|^\s*\{"', re.I)
FENCE = re.compile(r'\s*(?:```|~~~)')
# A paste a host attached, such as Trailcam's.
ATTACHED = re.compile(r'<ATT\b[^>]*>(.*?)</ATT>', re.S)
ANSWER = re.compile(r'(?<=[:?.\s])(yes|yep|yeah|no|nope|ok|okay|done|go|go ahead|approved?|merged)[\s.!,]*$', re.I)
# Under this heading a reply lists every open question at once; it does not say what the reply is about.
OPEN_QUESTIONS = 'Still waiting on you'


class Pages:
    """The trigger words of every page, each with its grade, how far the page owns it and how many pages list it."""

    def __init__(self, texts, triggers, counts=None):
        """counts: what `counts` of an earlier object said; used while the pages are the same, else counted again."""
        self.key = hashlib.sha256(json.dumps([texts, triggers]).encode()).hexdigest()
        key, _, terms = (counts or '').partition('\n')
        self.fresh = key != self.key
        self.terms = self.count(texts, triggers) if self.fresh else json.loads(terms)

    @property
    def counts(self):
        """The counted words as text for the host to keep and send with the next message."""
        return self.key + '\n' + json.dumps(self.terms, ensure_ascii=False, separators=(',', ':'))

    @classmethod
    def count(cls, texts, triggers):
        bodies = {}
        for page, text in texts.items():
            line = TRIGGER_LINE.match(text)
            bodies[page] = spaced(text[:line.start(1)] + text[line.end(1):] if line else text)
        words = {page: {word: raw for raw in listed if (word := spaced(raw)).strip()}
                 for page, listed in triggers.items()}
        uses, lists = {}, {}
        for listed in words.values():
            for word in listed:
                lists[word] = lists.get(word, 0) + 1
                if word not in uses:
                    uses[word] = {page: n for page, body in bodies.items() if (n := body.count(word))}
        return {page: [(word, cls.grade(word, raw, len(uses[word]), len(bodies)),
                        uses[word].get(page, 0) / sum(uses[word].values()) if uses[word] else 1, lists[word])
                       for word, raw in listed.items()] for page, listed in words.items()}

    @staticmethod
    def grade(word, raw, used, pages):
        if NAME.search(raw) and ' ' not in raw:
            return 'name'
        if word.count(' ') > 2:
            return 'phrase'
        # In a store of one or two pages every word is in half of them; one page alone makes no word everyday.
        return 'everyday' if used > 1 and used * 2 >= pages else 'plain'

    def points(self, parts):
        """{page: points} for the [(kind, text)] parts of one message."""
        kinds = {}
        for kind, text in parts:
            kinds[kind] = kinds.get(kind, '') + spaced(text)
        out = {}
        for page, terms in self.terms.items():
            total = sum(GRADES[grade] * own * max(KINDS[kind] for kind in found) / lists
                        for word, grade, own, lists in terms if (found := [k for k, text in kinds.items() if word in text]))
            if total:
                out[page] = total
        return out


def flat(text):
    return ' '.join(re.findall(r"[\w#']+", text.casefold()))


def split_links(kind, text):
    at = 0
    for match in LINK.finditer(text):
        yield kind, text[at:match.start()]
        yield 'link', match[0]
        at = match.end()
    yield kind, text[at:]


def parts(text, replies=()):
    """The message cut into typed, quoted (also from the agent's `replies`), link and pasted text."""
    out = [('pasted', block) for block in ATTACHED.findall(text)]
    text = ATTACHED.sub('\n', text)
    heard = ' '.join(map(flat, replies))
    fenced = output = False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        output = bool(line.strip()) and (output or bool(OUTPUT.search(line[:500])))
        if fenced or output:
            out.append(('pasted', line))
            continue
        if line.lstrip().startswith('>'):
            out += split_links('quoted', line)
            continue
        answer = ANSWER.search(line)
        asked = line[:answer.start()] if answer else line
        head, colon, tail = line.partition(':')
        said = lambda words, least: len(words) > least and words in heard
        if answer and said(flat(asked), 2):
            out += [*split_links('quoted', asked), ('typed', answer[0])]
        elif said(flat(line), 14) and text.strip() != line.strip():
            out += split_links('quoted', line)
        elif colon and said(flat(head), 2) and not head.endswith(('http', 'https')):
            out += [*split_links('quoted', head), *split_links('typed', tail)]
        else:
            out += split_links('typed', line)
    return [(kind, piece) for kind, piece in out if piece.strip()]


def order(points):
    return sorted(points, key=lambda page: (-points[page], page))


def best(points):
    """The page the ranking picks by itself, or None."""
    return next((page for page in order(points)[:1] if points[page] >= FLOOR), None)


def rank(pages, message, conversation=()):
    """(the ranking's own pick or None, up to six pages worth asking a model about).

    conversation: the [(role, text)] before the message, oldest first, with the roles user and assistant. What
    earlier messages named themselves, fading, and what the last reply was about add points to the shortlist only."""
    heat, replies = {}, []
    for role, text in conversation:
        if role == 'assistant':
            replies.append(text)
            continue
        heat = {page: value * FADE for page, value in heat.items() if value > GONE}
        if page := best(pages.points(parts(text, replies))):
            heat[page] = 1
    own = pages.points(parts(message, replies))
    said = pages.points([('typed', replies[-1].partition(OPEN_QUESTIONS)[0])]) if replies else {}
    top = max(said.values(), default=1)
    total = {page: own.get(page, 0) + heat.get(page, 0) + said.get(page, 0) / top for page in {*own, *heat, *said}}
    return best(own), order(total)[:SIZE]
