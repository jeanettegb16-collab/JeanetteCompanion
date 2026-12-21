"""Pure character request preparation. Report.payload is the transport JSON body."""
import math
import re

from companion.core.bindings import revision

RANGES = {'alternate_greeting': (0,79), 'temperature': (0, 2), 'top_p': (0, 1), 'max_tokens': (1, 1048576), 'context_limit': (64, 1048576), 'frequency_penalty': (-2, 2), 'presence_penalty': (-2, 2), 'seed': (-2147483648, 2147483647)}


def validate(values):
    if not isinstance(values, dict) or values.keys() - (RANGES.keys() | {'stop', 'system_prompt'}):
        raise ValueError('Unknown generation or prompt override')
    for key, value in values.items():
        if key == 'system_prompt':
            if not isinstance(value, str) or len(value.encode()) > 65536: raise ValueError('Invalid system prompt override')
        elif key == 'stop':
            if not isinstance(value, list) or len(value) > 4 or not all(isinstance(x, str) and 0 < len(x) <= 256 for x in value): raise ValueError('Use up to four nonempty stop sequences')
        else:
            lo, hi = RANGES[key]
            if type(value) not in (int, float) or not lo <= value <= hi or not math.isfinite(value) or (key in ('context_limit', 'seed', 'max_tokens', 'alternate_greeting') and type(value) is not int):
                raise ValueError(f'{key} must be within {lo}..{hi} and have the correct numeric type')
    return values


def validate_opening(snap, values, *, has_history=False):
    if 'alternate_greeting' not in values:
        return
    if has_history:
        raise ValueError('Alternate greetings are only available before the first turn')
    choices = snap['character']['prompt'].get('alternate_greetings') or []
    if values['alternate_greeting'] >= len(choices):
        raise ValueError('Alternate greeting does not exist (index starts at zero)')


def cost(messages):
    return sum(8 + len(m['content'].encode('utf8')) for m in messages)


def prepare(snap, history, draft, model, per_call):
    if history and 'alternate_greeting' in per_call:
        raise ValueError('Alternate greetings are only available before the first turn')
    c, p = (snap[k]['prompt'] for k in ('character', 'persona'))
    names = {'char': c['name'], 'user': p['name']}
    def sub(text):
        return re.sub(r'\{\{(char|user)\}\}', lambda m: names[m[1].lower()], text, flags=re.I)
    settings = {'context_limit': snap.get('context_limit', 32768), 'max_tokens': 1024, 'temperature': c.get('temperature') if c.get('temperature') is not None else 0.7, 'system_prompt': snap['global']}
    for source in (snap['overrides'], per_call):
        for key, value in validate(source).items(): settings[key] = value
    limit = settings.pop('context_limit')
    layers = []
    def layer(label, text, prefix=''):
        if text is not None and not isinstance(text, str): raise ValueError('Invalid text for '+label)
        if text and text.strip(): layers.append({'name': label, 'content': prefix + sub(text.strip())})
    layer('global or overridden base', settings.pop('system_prompt'))
    layer('character system', c.get('system_prompt'))
    layer('character instruction', c.get('instruction'))
    for key in ('description', 'personality', 'scenario', 'example_dialogue'):
        layer(key, c.get(key), key.replace('_', ' ').capitalize() + ': ')
    layer('persona identity', 'The person you are talking to is {{user}}.' + ('\n\n' + p['description'] if p.get('description') else ''))
    for key in ('appearance', 'background_text', 'instructions'):
        layer('persona '+key, p.get(key), 'Persona '+key.replace('_',' ')+': ')
    initial = []
    greeting = settings.pop('alternate_greeting', None)
    if not history and greeting is not None:
        choices = c.get('alternate_greetings') or []
        validate_opening(snap, {'alternate_greeting': greeting})
        initial.append({'role':'assistant','content':sub(choices[greeting])})
    elif not history:
        for m in c.get('initial_messages') or []:
            if m['author'] == 'system': layer('opening instruction', m['content'])
            else: initial.append({'role': 'assistant' if m['author']=='ai' else 'user', 'content': sub(m['content'])})
    layer('post-history instruction', c.get('post_history_instructions'))
    layer('reminder', c.get('reminder'))
    leading = [{'role': 'system', 'content': '\n\n'.join(x['content'] for x in layers)}] + initial
    available = limit - settings['max_tokens']
    remaining = available - cost(leading) - cost(draft) - 8
    if remaining < 0: raise ValueError('Mandatory prompt, draft and reserved output exceed the context limit')
    groups = []
    for msg in history:
        if msg['role'] == 'user' or not groups: groups.append([])
        groups[-1].append({k: msg[k] for k in ('role', 'content')})
    index = len(groups)
    while index and cost(groups[index-1]) <= remaining:
        remaining -= cost(groups[index-1]); index -= 1
    included = [m for g in groups[index:] for m in g]
    excluded = [m for g in groups[:index] for m in g]
    payload = dict(settings, messages=leading + included + draft)
    if model: payload['model'] = model
    if payload.get('stop') == []: del payload['stop']
    return {'binding': revision(snap), 'source_revisions': {k:revision(snap[k]) for k in ('character','persona','global','overrides')}, 'global_source': snap.get('global_source','captured'), 'identities': {role: snap[role]['id'] for role in ('character','persona')}, 'layers': layers, 'included': included, 'excluded': excluded, 'draft': draft, 'context_limit': limit, 'reserved_output': settings['max_tokens'], 'estimated_input': available-remaining, 'estimate_method': 'UTF-8 bytes + 8 per message + 8 framing; not provider tokenizer counts', 'payload': payload, 'payload_revision': revision(payload)}
