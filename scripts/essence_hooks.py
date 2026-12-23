"""Shipped hooks: general rules every host gets, on unless the person switches them off.

A reply hook reads the finished reply (with quotes and code already removed) plus facts only the host knows.
An action hook reads the facts of an action the agent is about to take. The host gathers the facts; the
companion decides whether the rule is broken and words the reason. Neither kind stores conversation text.
"""
import re

RESTART_CLAIM = re.compile(
    r"\b(?:i'?m back|i am back|i(?:'ve| have)? (?:just )?restarted(?= *(?:[.,;:!]|$| and\b| so\b))"
    r"|(?:after|since) (?:my|this|a|the) restart\b(?! of)"
    r"|(?:session|trailcam) (?:was |has |just )?restarted)\b", re.I | re.M)


def _restart_claim(said, facts):
    # Only the host knows whether its process started after the previous reply; without that fact, stay silent.
    if facts.get('restarted') is not False:
        return None
    hit = RESTART_CLAIM.search(said.replace('\u2019', "'"))
    return hit.group(0) if hit else None


def _spawn_guard(facts):
    # The host names, for each new agent, the agents it started earlier that run now with the same name or brief.
    held = facts.get('held')
    if isinstance(held, list):
        for item in held:
            if isinstance(item, dict) and isinstance(item.get('key'), str) and isinstance(item.get('agent'), str):
                return f"{item['key']} (agent {item['agent']} is still running)"
    twice = facts.get('twice')
    return f'{twice} (named by two new agents in one call)' if isinstance(twice, str) else None


def _wait_for_go(facts):
    # The host judges the person's recent messages and says whether they gave a go for the work.
    if facts.get('go') is not False:
        return None
    action = facts.get('action')
    return action if isinstance(action, str) and action else 'this work'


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
    'wait-for-go': {
        'kind': 'action',
        'judge': _wait_for_go,
        'examples': ['Editing files or starting an agent before the person said to go ahead.'],
        'reason': ('The person has not given a go for this work yet ({hit}). Do not build. Tell the person your plan '
                   'in a few lines and wait for their go.'),
    },
}


def public(key, enabled):
    hook = SHIPPED[key]
    return {'id': key, 'enabled': enabled, 'reason': hook['reason'], 'examples': list(hook['examples']),
            'shipped': True, 'kind': hook['kind']}


def reason(key, hit):
    return SHIPPED[key]['reason'].replace('{hit}', hit[:256]).replace('{id}', key)
