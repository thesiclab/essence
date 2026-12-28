"""Rules for learning from the person's own words. Pure standard-library code: the Hermes adapter imports this file
from its bundled companion (quote, duplicate and label rules); native hosts reach it through the protocol."""
import re

LABELS = ('change', 'correction', 'ambiguous')
MAX_SPAN = 500
MAX_PENDING = 20
REMEMBER = re.compile(r'\Aremember this(?:[ \t]*:[ \t]?|[ \t]*\r?\n)([\s\S]+)\Z', re.I)
# The reasons on a learned fact. In a record of Essence 5 or earlier, a "Suggested" fact waits for review.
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
    """True for a record of Essence 5 or earlier whose edits only append learned facts to portrait sections."""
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
