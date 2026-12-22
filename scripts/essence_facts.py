"""Rules every host shares for learning facts from the person's own words. Pure standard-library code: the
Hermes adapter imports this file from its bundled companion; native hosts reach it through the protocol."""
import re

LABELS = ('change', 'correction', 'ambiguous')
MAX_SPAN = 500
MAX_PENDING = 20
REMEMBER = re.compile(r'\Aremember this(?:[ \t]*:[ \t]?|[ \t]*\r?\n)([\s\S]+)\Z', re.I)
# Where a "remember this" note goes on a native store: facts that stay true for weeks.
REMEMBER_SECTION = 'active-context'
# The reasons Essence writes on a learned fact. A "Suggested" fact waits for review.
REASON = re.compile(r'(Confirmed|Suggested) (change|correction|ambiguous): (?:verbatim user statement|you asked to remember this)\Z')
REMEMBERED = 'Confirmed change: you asked to remember this'
# What the model sees in place of a "remember this" message: it is saved without a model.
SAVED = '[saved with remember this]'
# A sentence shorter than this is never treated as repeated memory: "Yes." or "Done." say nothing new anyway.
ECHO_MIN = 24
SENTENCE = re.compile(r'(?<=[.!?:;])\s+|["“”]')


def explicit_text(text):
    """The words after a leading "remember this", or None. Such a message is saved as it is, never inferred from."""
    match = REMEMBER.fullmatch(text)
    return match[1] if match and match[1].strip() else None


def whole_sentence(span, text):
    """A span counts only as a whole sentence or line of the user's words, so a partial
    quote cannot drop a negation or condition ("I prefer" from "I prefer not to ...")."""
    for match in re.finditer(re.escape(span), text):
        before, after = text[:match.start()].rstrip(), text[match.end():]
        if ((not before or before[-1] in '.!?:' or '\n' in text[len(before):match.start()])
                and (not after.strip() or after[0] == '\n' or span[-1] in '.!?' and after[0].isspace())):
            return True
    return False


def plain_span(span):
    return (isinstance(span, str) and bool(span) and span == span.strip() and len(span) <= MAX_SPAN
            and not any(c in span for c in '\r\n'))


def duplicate(span, section_text):
    """The section already holds this exact line."""
    return any(line.removeprefix('- ').strip() == span for line in section_text.splitlines())


def waits(label, conflicts, hold=False):
    """An ambiguous fact, and one that contradicts or replaces a fact still waiting for review, always waits."""
    return label == 'ambiguous' or bool(conflicts) or hold


def reason(label, held):
    return f"{'Suggested' if held else 'Confirmed'} {label}: verbatim user statement"


def label(reason_text):
    """The label of a learned fact's reason (change, correction or ambiguous), else None."""
    match = REASON.match(reason_text)
    return match[2] if match else None


def fact_record(record):
    """True for a proposal whose edits only append learned facts to portrait sections. Approving one applies
    the facts to the portrait as it is then, so a fact that waited for review still lands after other changes."""
    edits = record['edits']
    return (record.get('schemaVersion', 1) == 2 and bool(edits) and all(
        'append' in e and e['documentId'] == 'portrait' and e['sectionId'] != 'landscapes'
        and REASON.match(e['reason']) for e in edits))


def held_record(record):
    """True for a recorded proposal whose facts all wait for review."""
    return fact_record(record) and all(e['reason'].startswith('Suggested ') for e in record['edits'])


def pending(records, profile):
    """Facts of this profile waiting for review, newest first: {sectionId: [{"id", "text"}]}."""
    out = {}
    for record in reversed(list(records)):
        if (record['status'] == 'pending' and record['source']['profileId'] == profile and held_record(record)
                and len(record['edits']) == 1):
            rows = out.setdefault(record['edits'][0]['sectionId'], [])
            if len(rows) < MAX_PENDING:
                rows.append({'id': record['proposalId'], 'text': record['edits'][0]['append']})
    return out


def _norm(text):
    return ' '.join(re.sub(r'^[ \t]*(?:[-*+>#]+|\d+[.)])[ \t]*', '', text).split()).lower()


def corpus(documents):
    """Every line of memory, normalized, for without_echo: the joined text and the lines long enough to count."""
    lines = [_norm(line).rstrip('.!?;:') for text in documents for line in text.splitlines()]
    return '\n'.join(lines), [line for line in lines if len(line) >= ECHO_MIN]


def repeated(sentence, memory):
    """The sentence is part of a memory line, or quotes a whole memory line ("Your notes say: <line>")."""
    text, lines = memory
    words = _norm(sentence).rstrip('.!?;:')
    return len(words) >= ECHO_MIN and (words in text or any(line in words for line in lines))


def without_echo(text, memory):
    """The agent's text without the sentences it repeated from memory (`memory` comes from corpus()), so text
    the agent was handed is never learned as new."""
    lines = []
    for line in text.split('\n'):
        parts = SENTENCE.split(line)
        kept = [p for p in parts if not repeated(p, memory)]
        if len(kept) == len(parts):
            lines.append(line)
        elif ' '.join(kept).strip():
            lines.append(' '.join(p.strip() for p in kept if p.strip()))
    return '\n'.join(lines).strip() or '[repeated memory left out]'


class Invalid(Exception):
    """The answer does not have the facts shape."""


FIELDS = {'message', 'sectionId', 'kind', 'span', 'conflicts'}
# A host may add "hold": true to make a fact wait for review under a stricter rule of its own; never less.
OPTIONAL = {'hold'}


def checked(items, messages, sections, known):
    """Check facts against the user messages they quote. `sections` are the portrait sections facts may go to,
    `known` maps a section to the ids of the facts there that wait for review, the only ones a fact may name as
    the one it contradicts or replaces (conflicts). Returns (facts, skipped); each fact is
    {message, sectionId, label, span, held}. A wrong shape raises Invalid; a fact its message does not back
    is skipped with a fixed reason."""
    if not isinstance(items, list) or len(items) > sum(m['role'] == 'user' for m in messages):
        raise Invalid()
    facts, skipped, used = [], [], set()
    for index, item in enumerate(items):
        if (not isinstance(item, dict) or not FIELDS <= item.keys() <= FIELDS | OPTIONAL
                or type(item.get('hold', False)) is not bool or type(item['message']) is not int
                or item['sectionId'] not in sections or item['kind'] not in LABELS
                or not isinstance(item['span'], str)
                or not (item['conflicts'] is None or isinstance(item['conflicts'], str))):
            raise Invalid()
        number, section, span, conflicts = item['message'], item['sectionId'], item['span'], item['conflicts']
        message = messages[number] if 0 <= number < len(messages) else None
        why = None
        if message is None or message['role'] != 'user':
            why = 'not a user message'
        elif number in used:
            why = 'one fact per user message'
        elif explicit_text(message['text']) is not None:
            why = 'saved as remember this'
        elif not plain_span(span) or not whole_sentence(span, message['text']):
            why = 'quote not found in the message'
        elif conflicts is not None and conflicts not in known.get(section, ()):
            why = 'conflict names no pending fact in that section'
        if why:
            skipped.append({'fact': index, 'reason': why})
            continue
        used.add(number)
        facts.append({'message': number, 'sectionId': section, 'label': item['kind'], 'span': span,
                      'held': waits(item['kind'], conflicts, item.get('hold', False))})
    return facts, skipped

