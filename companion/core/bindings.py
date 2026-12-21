"""Thread-owned immutable prompt and presentation revisions (no provider credentials)."""
import hashlib
import json

from companion.core import artwork as A

PROMPT = {
    'character': ('name', 'description', 'personality', 'scenario', 'instruction', 'system_prompt', 'initial_messages', 'alternate_greetings', 'example_dialogue', 'reminder', 'post_history_instructions', 'temperature'),
    'persona': ('name', 'description', 'appearance', 'background_text', 'instructions'),
}


def revision(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def identity(role, record, directory):
    raw = record.raw
    fields = {key: raw[key] for key in PROMPT[role] if key in raw}
    fields['name'] = getattr(record, 'name', None) or raw.get('name') or record.id
    validate_fields(role, fields)
    art = {role + '_avatar': A.capture(record, 'avatar', directory)}
    if role == 'character':
        slot = A.display_slot(record)
        art.update(display=A.capture(record, slot, directory) if slot else None,
                   background=A.capture(record, 'background', directory) if 'background' in (raw.get('artwork') or {}) or raw.get('display') else None)
    return {'id': record.id, 'prompt': fields, 'presentation': {k: raw[k] for k in ('name', 'display_name', 'tagline', 'artwork') if k in raw}, 'art': art}


def validate_fields(role, fields):
    for key, value in fields.items():
        if key not in PROMPT[role]: raise ValueError('Unexpected snapshot prompt field')
        if value is None: continue
        if key == 'temperature':
            if type(value) not in (float,int): raise ValueError('Invalid character temperature')
        elif key == 'alternate_greetings':
            if not isinstance(value,list) or not all(isinstance(x,str) for x in value): raise ValueError('Invalid alternate greetings')
        elif key == 'initial_messages':
            if not isinstance(value,list) or not all(isinstance(m,dict) and m.get('author') in ('user','ai','system') and isinstance(m.get('content'),str) for m in value): raise ValueError('Invalid initial messages')
        elif not isinstance(value,str): raise ValueError('Invalid prompt field: '+key)


def capture(card, persona, system, directory):
    return {'version': 1, 'character': identity('character', card, directory), 'persona': identity('persona', persona, directory), 'global': system, 'overrides': {}}


def presentation(snapshot):
    view = {'artwork': {'version': 1}}
    for role in PROMPT:
        who = snapshot[role]
        view[role + '_id'] = who['id']
        view[role + '_snapshot'] = who['presentation']
        view['artwork'].update(who['art'])
    return view


def install(meta, snapshot):
    ref = revision(snapshot)
    meta.setdefault('binding_revisions', {})[ref] = snapshot
    meta['active_binding'] = ref
    return ref


def validate(meta, messages):
    revisions = meta.get('binding_revisions', {})
    if 'active_binding' not in meta and 'binding_revisions' not in meta:
        return not any('binding_ref' in m for m in messages)
    try:
        if meta['active_binding'] not in revisions:
            return False
        for ref, snap in revisions.items():
            if revision(snap) != ref or snap['version'] != 1 or not isinstance(snap['global'], str) or not isinstance(snap['overrides'], dict):
                return False
            from companion.core.preparation import validate as valid_overrides
            valid_overrides(snap['overrides'])
            if 'context_limit' in snap: valid_overrides({'context_limit':snap['context_limit']})
            for role in PROMPT:
                who = snap[role]
                validate_fields(role, who['prompt'])
                if not isinstance(who['id'], str) or not all(isinstance(who[k], dict) for k in ('prompt', 'presentation', 'art')) or not isinstance(who['prompt']['name'], str):
                    return False
        return all('binding_ref' not in m or m['binding_ref'] in revisions for m in messages)
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        return False
