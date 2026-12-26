"""Shipped hooks: rules about Essence itself, on unless the person switches them off.

An action hook reads the facts of an action the agent has just taken, and may read the person's own store. The host
gathers the facts; the companion decides whether the rule is broken and words the reason. It stores no conversation
text.
"""
import re


def _brush_rules(facts, root):
    # After an edit to a landscape, that page is checked. After an edit to a landscape or brush, so are the rules in
    # the person's own brush-rules.json; no file means none.
    document = facts.get('document')
    if not isinstance(document, str) or document.split(':', 1)[0] not in ('landscape', 'brush'):
        return None
    import essence_landscapes as landscapes  # only here: it loads the brush-rules module
    st = landscapes.Store(root)
    rules, found = st.rules()
    page = document.startswith('landscape:')
    if page:
        found += st.edited(document, facts.get('written'))
    if rules:
        for name in [document] if page else landscapes.content.ids(root, 'landscape'):
            text = st.text(name)
            if text is not None:
                found += landscapes.brushes(name, text, rules, lambda b: st.text('brush:' + b))
    said = {}
    for p in found[:8]:
        where = f" (line {p['line']})" if 'line' in p else ''
        said.setdefault(p['documentId'] or 'brush-rules.json', []).append(p['message'].rstrip('.') + where)
    return '; '.join(f"{name}: {'; '.join(messages)}" for name, messages in said.items()) or None


HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
# Text handed to a program that prints or stores it is not a command.
SAY = re.compile(r"(?:^|[;&|(\n])\s*(?:echo|printf|git\s+(?:commit|tag)\b[^\n;&|]*?\s-m)\s+"
                 r"(\"(?:[^\"\\]|\\.)*\"|'[^']*')")
# A command position: the start, after ; & | ( a newline, a backtick or $(, or the text a shell wrapper runs, with
# optional VAR=value and sudo/env/xargs in front. A merge is often guarded, so it also follows then, do, else, { and
# a case label, and a variable in front may have a quoted value or a $(...) with spaces.
SUBST = r"\$\((?:[^()]|\([^()]*\))*\)"
VALUE = (r"(?:\"(?:" + SUBST + r"|\$(?!\()|[^\"\\$]|\\.)*\"|'[^']*'|" + SUBST + r"|\$(?!\()|[^\s\"'`;&|()$])*")
MERGE_CMD = (r"(?:^|[;&|(\n`]|\$\(|\)\s*(?=\{)|(?:\bin\s|;;|\n)[^\n()]{0,300}\)"
             r"|(?:(?:ba|z|da|k)?sh\s+(?:-\w+\s+)*-\w*c\s+|eval\s+|ssh\s+[^\n;&|]*?\s)[\"'])\s*"
             r"(?:(?:then|do|else|\{)\s+)*(?:[A-Za-z_][A-Za-z0-9_]*=" + VALUE + r"\s+)*"
             r"(?:(?:sudo|env|xargs|nohup|time|command|exec|timeout\s+\S+)\s+)*(?:[A-Za-z_][A-Za-z0-9_]*=" + VALUE + r"\s+)*")
GH_MERGE = re.compile(MERGE_CMD + r"(?:[\w./~-]*/)?(?:[\w]+-)?gh\s+(?:-\S+\s+\S+\s+)*(?:pr\s+(?:-\S+\s+\S+\s+)*merge\b|api\b[^\n;&|]*/pulls/[^/\s]+/merge\b)")


def merges(command):
    """True when the command merges a pull request."""
    text = SAY.sub(lambda m: m.group(0)[:m.start(1) - m.start(0)] + "''", HEREDOC.sub('\n', command))
    return bool(GH_MERGE.search(text))


SHIPPED = {
    'brush-rules': {
        'kind': 'action',
        'judge': _brush_rules,
        'examples': ['A landscape mentions a platform but its Brushes line names none of that platform\'s brushes.',
                     'An edited landscape has no Triggers: line.'],
        'reason': 'After your edit, the Essence files have these problems: {hit}. Fix them with a small exact edit.',
    },
}


def public(key, enabled):
    hook = SHIPPED[key]
    return {'id': key, 'enabled': enabled, 'reason': hook['reason'], 'examples': list(hook['examples']),
            'shipped': True, 'kind': hook['kind']}


def reason(key, hit):
    return SHIPPED[key]['reason'].replace('{hit}', hit[:512]).replace('{id}', key)
