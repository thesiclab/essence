"""Shipped hooks: general rules every host gets, on unless the person switches them off.

A reply hook reads the finished reply (with quotes and code already removed) plus facts only the host knows.
An action hook reads the facts of an action the agent is about to take or has just taken, and may read the
person's own store. The host gathers the facts; the companion decides whether the rule is broken and words the
reason. Neither kind stores conversation text.
"""
import json
import re

import essence_store as store

RESTART_CLAIM = re.compile(
    r"\b(?:i'?m back|i am back|i(?:'ve| have)? (?:just )?restarted(?= *(?:[.,;:!]|$| and\b| so\b))"
    r"|(?:after|since) (?:my|this|a|the) restart\b(?! of)"
    r"|(?:session|trailcam) (?:was |has |just )?restarted)\b", re.I | re.M)


def _restart_claim(said, facts, reply):
    # Only the host knows whether its process started after the previous reply; without that fact, stay silent.
    if facts.get('restarted') is not False:
        return None
    hit = RESTART_CLAIM.search(said.replace('\u2019', "'"))
    return repr(hit.group(0)) if hit else None


def _spawn_guard(facts, root):
    # The host names, for each new agent, the agents it started earlier that run now with the same name or brief.
    held = facts.get('held')
    if isinstance(held, list):
        for item in held:
            if isinstance(item, dict) and isinstance(item.get('key'), str) and isinstance(item.get('agent'), str):
                return f"{item['key']} (agent {item['agent']} is still running)"
    twice = facts.get('twice')
    return f'{twice} (named by two new agents in one call)' if isinstance(twice, str) else None


ENDED_SHORT = {'failed', 'cancelled'}


def _unfinished_work(said, facts, reply):
    # The host lists the background agents and jobs the agent started that ended since a reply was last checked.
    # The reply must name each one that failed or was cancelled. What it says about them is not judged: "Builder
    # finished two of the three files" and a false "Builder finished the parser" look alike. The whole reply
    # counts: names are often written as code.
    ended = facts.get('ended')
    if not isinstance(ended, list):
        return None
    missing = [f"{x['id']} ({x['status']})" for x in ended
               if isinstance(x, dict) and isinstance(x.get('id'), str) and x['id'].strip()
               and x.get('status') in ENDED_SHORT
               and not re.search(r'(?<![\w.-])' + re.escape(x['id'].strip()) + r'(?![\w-])', reply, re.I)]
    return ', '.join(missing) + ' not named' if missing else None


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


OWNERS_FILE = 'repo-delete.json'
HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
# Text handed to a program that prints or stores it is not a command.
SAY = re.compile(r"(?:^|[;&|(\n])\s*(?:echo|printf|git\s+(?:commit|tag)\b[^\n;&|]*?\s-m)\s+"
                 r"(\"(?:[^\"\\]|\\.)*\"|'[^']*')")
# A command position: the start, after ; & | ( a newline, a backtick or $(, or the text a shell wrapper runs,
# with optional VAR=value and sudo/env/xargs in front.
CMD = (r"(?:^|[;&|(\n`]|\$\(|(?:(?:ba|z|da|k)?sh\s+(?:-\w+\s+)*-\w*c\s+|eval\s+|ssh\s+[^\n;&|]*?\s)[\"'])\s*"
       r"(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:(?:sudo|env|xargs|nohup|time|command|exec|timeout\s+\S+)\s+)*")
GH_DELETE = re.compile(CMD + r"gh\s+repo\s+delete\b([^\n;&|]*)")
DELETE_FLAG = re.compile(r"(?:-X\s*|--method[=\s]+|--request[=\s]+)[\"']?DELETE\b", re.I)
API_REPO = re.compile(r"(?:api\.github\.com/|(?<![\w/.-])/?)repos/([^/\s\"'?#]+)/([^/\s\"'?#]+)(/[^\s\"'?#]*)?")
GH_API = re.compile(CMD + r"gh\s+api\b([^\n;&|]*)")
CURL = re.compile(CMD + r"curl\b([^\n;&|]*)")
UNREADABLE = re.compile(r"[$`]|\{[^}]*\}")


def _owner(arg):
    """Owner from OWNER/REPO, github.com/OWNER/REPO or a URL; None when no repo is named, '' when unreadable."""
    for token in arg.split():
        if token.startswith('-'):
            continue
        token = token.strip('"\'')
        if match := re.search(r'github\.com[:/]+([^/\s]+)/[^/\s]+', token):
            return match.group(1)
        return token.split('/', 1)[0] if re.fullmatch(r'[^/\s]+/[^/\s]+', token) else ''
    return None


def repo_deletes(command):
    """(owner or None, what) for every GitHub repository delete the command would run."""
    text = SAY.sub(lambda m: m.group(0)[:m.start(1) - m.start(0)] + "''", HEREDOC.sub('\n', command))
    found = [(_owner(m.group(1)), 'gh repo delete' + m.group(1).rstrip()) for m in GH_DELETE.finditer(text)]
    for rx, name in ((GH_API, 'gh api'), (CURL, 'curl')):
        for m in rx.finditer(text):
            rest = m.group(1)
            if not DELETE_FLAG.search(rest):
                continue
            named = False
            for repo in API_REPO.finditer(rest):
                named = True
                if not (repo.group(3) or '').strip('/'):  # a path below the repo (a branch, a label) is not one
                    found.append((repo.group(1), f'{name} DELETE repos/{repo.group(1)}/{repo.group(2)}'))
            if not named and 'repos' in rest and UNREADABLE.search(rest):
                found.append(('', f'{name} DELETE on a repos path that cannot be read'))
    return found


# A merge is often guarded, so its command position also follows then, do, else, { and a case label, and a
# variable in front may have a quoted value or a $(...) with spaces.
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


def _allowed(root):
    try:
        raw = json.loads(store.read_at(root, OWNERS_FILE, 64 * 1024).decode('utf-8'))
    except (FileNotFoundError, ValueError):
        return set()
    owners = raw.get('allowed_owners') if isinstance(raw, dict) else None
    return {o.lower() for o in owners if isinstance(o, str) and o} if isinstance(owners, list) else set()


def _repo_delete(facts, root):
    command = facts.get('command')
    if not isinstance(command, str) or 'delete' not in command.lower():
        return None
    allowed, bad = None, []
    for owner, what in repo_deletes(command):
        if owner is None:
            bad.append(f'{what.strip()} names no repository, so it would delete the one the shell is in')
        elif not owner or UNREADABLE.search(owner):
            bad.append(f'{what.strip()}: the owner cannot be read')
        else:
            allowed = _allowed(root) if allowed is None else allowed
            if owner.lower() not in allowed:
                bad.append(f"{what.strip()}: owner '{owner}' is not allowed")
    return '; '.join(bad) or None


SHIPPED = {
    'restart-claim': {
        'kind': 'reply',
        'judge': _restart_claim,
        'examples': ["I'm back after the restart."],
        'reason': ('You said a restart happened ({hit}), but this process did not restart since your last reply. '
                   'Missing context is not a restart. Drop the claim.'),
    },
    'spawn-guard': {
        'kind': 'action',
        'judge': _spawn_guard,
        'examples': ['Starting a second agent on a brief while the first one still runs.'],
        'reason': ('An agent is already working on this: {hit}. Do not start another. Check on the running agent, '
                   'or wait for it to finish.'),
    },
    'unfinished-work': {
        'kind': 'reply',
        'judge': _unfinished_work,
        'examples': ['A background agent failed and the reply moves on without naming it.'],
        'reason': ('Work you started ended short since you last reported it: {hit}. Name each agent or job and say '
                   'what happened to it. It stays on your open list until it is done or the person drops it.'),
    },
    'brush-rules': {
        'kind': 'action',
        'judge': _brush_rules,
        'examples': ['A landscape mentions a platform but its Brushes line names none of that platform\'s brushes.',
                     'An edited landscape has no Triggers: line.'],
        'reason': 'After your edit, the Essence files have these problems: {hit}. Fix them with a small exact edit.',
    },
    'repo-delete': {
        'kind': 'action',
        'judge': _repo_delete,
        'examples': ['gh repo delete someone/project --yes'],
        'reason': ('Blocked: this command deletes a GitHub repository ({hit}). Repositories are deleted only for '
                   'owners the person allows, and the list is empty until they fill it. To allow an owner, the person '
                   'writes {store}/repo-delete.json: {"allowed_owners": ["owner-name"]}.'),
    },
}


def public(key, enabled):
    hook = SHIPPED[key]
    return {'id': key, 'enabled': enabled, 'reason': hook['reason'], 'examples': list(hook['examples']),
            'shipped': True, 'kind': hook['kind']}


def reason(key, hit, path=''):
    return SHIPPED[key]['reason'].replace('{hit}', hit[:512]).replace('{id}', key).replace('{store}', path)
