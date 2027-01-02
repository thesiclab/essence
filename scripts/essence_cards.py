"""Cards and history: the small details of a landscape, their dates, and the lines of its ## Now part.

Pure text code; the callers read and write the files. A card is one part of cards/<landscape>.md:

    ## Title
    Words: words, a person, would use
    Updated: 2027-01-22 17:15
    Count: 4            (optional: how often this lesson came up)
    Before: merge       (optional: merge, build or orders, the moment the card is shown)
    One to a few short lines.
"""
import datetime
from pathlib import Path
import re
import runpy

MOMENTS = ('merge', 'build', 'orders')
KINDS = ('new', 'same', 'replace', 'unclear')
KEY = re.compile(r'(Words|Updated|Count|Before):[ \t]*(.*)')
STAMP = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2})(?:[ T]([0-9]{2}:[0-9]{2}))?(?![0-9])')
MARKER = re.compile(r'(?:[-*+] )?')
UPDATED = re.compile(r'(Last updated:[ \t]*)[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2})?(?![0-9])')
FENCE = re.compile(r' {0,3}(`{3,}|~{3,})(.*)')
TOKEN = re.compile(r'[\w+#]+')
COMMON = frozenset(
    'about after all also always and any are ask because been before but can come does doing done for from get goes '
    'going had has have her him his how into its just keep like make may more most must need never not now one only '
    'other our out over please put same she should some such take than that the their them then there these they thing '
    'this time too use used uses very want was way were what when where which who why will with without would yes you '
    'your'.split())
ROTATE = Path(__file__).resolve().with_name('sketchbook-rotate')


def now():
    """The current time in the store's time zone, the same one sketchbook notes use."""
    return datetime.datetime.now(runpy.run_path(str(ROTATE))['zone']())


def stamp(at):
    return at.strftime('%Y-%m-%d %H:%M')


def age(match, at):
    """'written 9 days ago' for a date written at the start of a line; '' for a date still to come."""
    try:
        then = datetime.datetime.fromisoformat(match[1] + 'T' + (match[2] or '00:00'))
    except ValueError:
        return ''
    here = at.replace(tzinfo=None)
    seconds = (here - then).total_seconds()
    if seconds < 0:
        return ''
    days = int(seconds // 86400)
    if not days:
        if match[2] is None:
            return 'written today'
        n, unit = (int(seconds // 3600), 'hour') if seconds >= 3600 else (int(seconds // 60), 'minute')
    else:
        n, unit = days, 'day'
    return f"written {n} {unit}{'' if n == 1 else 's'} ago"


def visible(text):
    """(offset, line with its ending) for every line outside fenced code."""
    fence, offset = None, 0
    for raw in text.splitlines(keepends=True):
        mark = FENCE.fullmatch(raw.rstrip('\r\n'))
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = None
        elif mark:
            fence = mark[1]
        else:
            yield offset, raw
        offset += len(raw)


def part(text, heading):
    """(start, end) of the lines below one ## heading, or None."""
    start = None
    for offset, raw in visible(text):
        if start is not None and re.match(r'#{1,2} ', raw):
            return start, offset
        if start is None and raw.rstrip() == heading:
            start = offset + len(raw)
    return None if start is None else (start, len(text))


class Card:
    def __init__(self, title, words, updated, text, count=None, before=None, start=0, end=0):
        self.title, self.words, self.updated, self.text = title, words, updated, text
        self.count, self.before, self.start, self.end = count, before, start, end

    def render(self, at=None):
        """The card as stored; with `at`, as it is handed over: with its age."""
        updated = self.updated
        if at and (match := STAMP.match(updated)) and (old := age(match, at)):
            updated += f' ({old})'
        lines = [f'## {self.title}', 'Words: ' + ', '.join(self.words), 'Updated: ' + updated]
        if self.count:
            lines.append(f'Count: {self.count}')
        if self.before:
            lines.append(f'Before: {self.before}')
        return '\n'.join([*lines, self.text]) + '\n'


def parse(text):
    heads = [(offset, raw) for offset, raw in visible(text) if raw.startswith('## ') and raw[3:].strip()]
    cards = []
    for n, (start, raw) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else len(text)
        lines, keys = text[start + len(raw):end].splitlines(), {}
        while lines and (match := KEY.fullmatch(lines[0].rstrip())) and match[1] not in keys:
            keys[match[1]] = match[2]
            lines.pop(0)
        count = re.match(r'([0-9]{1,6})(?=\s|$)', keys.get('Count', ''))
        cards.append(Card(raw[3:].strip(), [w.strip() for w in keys.get('Words', '').split(',') if w.strip()],
                          keys.get('Updated', ''), '\n'.join(lines).strip('\n'),
                          int(count[1]) if count else None,
                          keys.get('Before', '').strip().lower() or None, start, end))
    return cards


def find(cards, title):
    return next((c for c in cards if c.title.casefold() == title.casefold()), None)


def remembered(span, held):
    """The person's exact words as a new card: titled by its first words, found by its longer ones."""
    title = first = ' '.join(re.sub(r'[`*_#,]', '', span).split()[:8])[:80].strip() or 'Remember this'
    n = 1
    while find(held, title):
        n += 1
        title = f'{first} ({n})'
    words = list(dict.fromkeys(w for w in TOKEN.findall(span.casefold()) if len(w) > 2 and w not in COMMON))[:12]
    return {'kind': 'new', 'title': title, 'words': words or [first], 'text': span}


def splice(text, card, new):
    """The cards file with `card` replaced by the text `new`."""
    tail = text[card.end:]
    return text[:card.start] + new + ('\n' + tail if tail else '')


def add(text, name, card):
    return (text.rstrip('\n') if text else f'# Cards: {name}') + '\n\n' + card.render()


def archive(text, name, old, at):
    """The history file with replaced text added, under the time it was replaced."""
    return ((text.rstrip('\n') if text else f'# History: {name}')
            + f'\n\nReplaced: {stamp(at)}\n{old.strip(chr(10))}\n')


def list_title(page, title, old=None):
    """The landscape page with a card's title in its ## Cards part, instead of the replaced card's title."""
    line = f'- {title}\n'
    page = page.rstrip('\n') + '\n'
    bounds = part(page, '## Cards')
    if bounds is None:
        return page + '\n## Cards\n\n' + line
    lines = page[bounds[0]:bounds[1]].splitlines(keepends=True)
    if old and f'- {old}' in [x.rstrip() for x in lines]:
        lines = [line if x.rstrip() == f'- {old}' else x for x in lines]
    else:
        at = max((n for n, x in enumerate(lines, 1) if x.strip()), default=0)
        # The first title of an empty part stands between blank lines.
        lines[at:at] = [line] if at else ['\n', line]
    return page[:bounds[0]] + ''.join(lines) + page[bounds[1]:]


def dated(before, after, at):
    """A changed landscape page: each line new in ## Now starts with the time, and Last updated: is today."""
    bounds, was = part(after, '## Now'), part(before, '## Now')
    if bounds:
        old = set(before[was[0]:was[1]].splitlines()) if was else set()
        dates = {at.strftime('%Y-%m-%d')} | {m[1] for x in old if (m := STAMP.match(x, MARKER.match(x).end()))}
        out, pos = [], bounds[0]
        for offset, raw in visible(after):
            line = raw.rstrip('\r\n')
            if not bounds[0] <= offset < bounds[1] or not line.strip() or line[0] in ' \t#' or line in old:
                continue
            mark = MARKER.match(line)[0]
            rest = line[len(mark):]
            # The line's own date goes: one with a time, today's, or that of the line it replaces. Any other
            # date is part of the fact.
            if (written := STAMP.match(rest)) and (written[2] or written[1] in dates):
                rest = rest[written.end():].lstrip(' :,-')
            out += [after[pos:offset], f'{mark}{stamp(at)} {rest}', raw[len(line):]]
            pos = offset + len(raw)
        after = after[:bounds[0]] + ''.join(out) + after[pos:]
    return UPDATED.sub(lambda m: m[1] + stamp(at), after, count=1)


def aged(text, at, lo=0, hi=None):
    """text[lo:hi] of a landscape page or cards file, with the age after each date of ## Now and of a card."""
    hi = len(text) if hi is None else hi
    now_part = part(text, '## Now') or (0, 0)
    out, pos = [], lo
    for offset, raw in visible(text):
        if not lo <= offset < hi:
            continue
        if now_part[0] <= offset < now_part[1]:
            match = STAMP.match(raw, MARKER.match(raw).end())
        else:
            match = STAMP.match(raw, 9) if raw.startswith('Updated: ') else None
        if match and offset + match.end() <= hi and (old := age(match, at)):
            out += [text[pos:offset + match.end()], f' ({old})']
            pos = offset + match.end()
    return ''.join(out) + text[pos:hi]


def spaced(text):
    return ' ' + ' '.join(TOKEN.findall(text.casefold())) + ' '


# A word that four or more landscapes share says little; alone it brings nothing.
GOOD = 0.3


def best(query, terms, limit):
    """The keys of `terms` ({(landscape, card number): words}) whose words the query holds, best first. Whole
    words only. A word counts less the more cards or landscapes carry it."""
    query, hits, shared, areas = spaced(query), {}, {}, {}
    for key, words in terms.items():
        for word in {spaced(w) for w in words}:
            if word.strip() and word in query:
                hits.setdefault(key, []).append(word)
                shared[word] = shared.get(word, 0) + 1
                areas.setdefault(word, set()).add(key[0])
    good = [key for key, words in hits.items() if sum(1 / len(areas[w]) for w in words) >= GOOD]
    return sorted(good, key=lambda key: -sum(1 / shared[w] for w in hits[key]))[:limit]
