"""Native identity editors; existing public card/persona API contracts stay intact."""
from fastapi.responses import Response
from companion.core import card_v2 as V
import hashlib
import os
import re

import yaml
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from anyio import CapacityLimiter

from companion.core import artwork as A, characters as C, personas as P, settings as S, threads as T
from companion.routers.common import make_auth_dependency

COMMON = ('name', 'display_name', 'description', 'notes', 'tags')
FIELDS = {
    'characters': COMMON + ('tagline', 'personality', 'scenario', 'instruction', 'system_prompt',
                            'initial_messages', 'alternate_greetings', 'example_dialogue', 'reminder',
                            'post_history_instructions', 'artwork', 'v2_metadata'),
    'personas': COMMON + ('appearance', 'background_text', 'instructions', 'artwork'),
}
LIST_FIELDS = ('tags', 'alternate_greetings', 'initial_messages')


def create_studio_router(config, cards_dir=None, personas_dir=None, threads_dir=None, backups_dir=None):
    backups_dir, _ = S.backup_roots(config, backups_dir)
    router = APIRouter(prefix='/api', dependencies=[Depends(make_auth_dependency(config.get('env', {}).get('ui_auth_token', '')))])
    cards_dir = cards_dir or C.default_cards_dir()
    personas_dir = personas_dir or P.default_personas_dir()
    threads_dir = threads_dir or T.default_threads_dir()
    limiter = CapacityLimiter(2)

    def scope(kind):
        if kind == 'characters':
            return cards_dir, C.load_card, C._validate, 'character', A.CHARACTER_SLOTS
        if kind == 'personas':
            return personas_dir, P.load_persona, P._validate, 'persona', A.PERSONA_SLOTS
        raise HTTPException(404, 'Unknown studio')

    def path_for(root, identity):
        if not S.is_file_component(identity):
            raise HTTPException(400, 'Invalid record ID')
        paths = [S.checked_file(root, identity + ext, write=True) for ext in ('.yaml', '.yml')]
        return next((path for path in paths if os.path.lexists(path)), paths[0])

    def load_record(loader, root, identity):
        try:
            return loader(identity, root)
        except (C.CardError, P.PersonaError):
            raise HTTPException(404, 'Record is missing or invalid') from None

    def revision(record):
        return hashlib.sha256(yaml.safe_dump(record.raw, allow_unicode=True).encode('utf8')).hexdigest()

    def expected(record, value):
        if value != revision(record):
            raise HTTPException(409, 'Record changed since opening; reopen it before writing')

    def view(kind, record, slots):
        return {'id': record.id, 'revision': revision(record),
                'fields': {k: record.raw[k] for k in FIELDS[kind] if k in record.raw},
                'legacy_slots': [k for k in slots if isinstance(record.raw.get(k), str) and record.raw[k]]}

    @router.post('/artwork')
    async def upload(request: Request):
        if request.headers.get('content-type') != 'application/octet-stream':
            raise HTTPException(415, 'Upload original raster bytes')
        async with limiter:
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > A.LIMIT:
                    raise HTTPException(413, 'Artwork exceeds 16 MiB')
                data.extend(chunk)
            try:
                return {'digest': await run_in_threadpool(A.upload, bytes(data), threads_dir)}
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
            except OSError:
                raise HTTPException(500, 'Artwork could not be saved') from None

    @router.post('/cards/import-preview')
    async def import_preview(request: Request):
        if request.headers.get('content-type') != 'application/octet-stream':
            raise HTTPException(415, 'Upload card bytes')
        def preview(data):
            fields, image = V.decode(data)
            C._validate('preview', fields)
            if image:
                digest = A.upload(data, threads_dir)
                frame = dict(digest=digest, fit='cover', aspect='3:4', x=50, y=50, zoom=100)
                fields['artwork'] = {'card': frame, 'display': frame.copy(), 'avatar': dict(frame, aspect='1:1')}
            S.validate_size(yaml.safe_dump(fields, allow_unicode=True), S.MAX_YAML_DOC_BYTES, 'character')
            return {'fields':fields,'compatibility':'Omitted V2 fields use import defaults. Extensions and character book are retained as inert data. No scripts or retrieval. Native instruction defaults to Portray {{char}}.'}
        async with limiter:
            data = bytearray()
            async for chunk in request.stream():
                if len(data)+len(chunk)>A.LIMIT: raise HTTPException(413,'Card exceeds import limit')
                data.extend(chunk)
                if len(data)>A.LIMIT or (len(data)>=8 and not data.startswith(V.PNG) and len(data)>V.LIMIT): raise HTTPException(413,'Card exceeds import limit')
            try:
                return await run_in_threadpool(preview,bytes(data))
            except (ValueError, TypeError, RecursionError, S.SettingsError) as e:
                raise HTTPException(400,str(e)) from None

    @router.get('/cards/{identity}/export/{fmt}')
    def export_card(identity: str, fmt: str):
        record = load_record(C.load_card,cards_dir,identity)
        try:
            card = V.export(record.raw)
            if len(card)>V.LIMIT: raise ValueError('Card exceeds interchange limit')
            if fmt=='json': return Response(card,media_type='application/json',headers={'Cache-Control':'no-store'})
            if fmt!='png': raise ValueError('Choose JSON or PNG')
            for slot in ('card','display','avatar'):
                digest=A.capture(record,slot,threads_dir)
                if not digest: continue
                with open(A.object_path(threads_dir,digest),'rb') as stream: image=stream.read(A.LIMIT+1)
                if image.startswith(V.PNG) and hashlib.sha256(image).hexdigest()==digest:
                    return Response(V.embed(image,card),media_type='image/png',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
            raise ValueError('Assign PNG card, display or avatar artwork first')
        except (OSError,ValueError) as e:
            raise HTTPException(400,str(e)) from None

    @router.get('/studio/{kind}')
    def list_records(kind: str):
        root, _, _, _, _ = scope(kind)
        with S.SETTINGS_LOCK:
            records, errors = (C.discover_cards(root) if kind == 'characters' else P.discover_personas(root))
            trash = S.checked_file(root, '.deleted', write=True)
            deleted = [] if not os.path.isdir(trash) else sorted(
                name for name in os.listdir(trash) if name.endswith(('.yaml', '.yml')) and S.is_file_component(name))
            return {'records': [{'id': r.id, 'name': r.raw.get('display_name') or r.name,
                                 'tags': r.raw.get('tags', [])} for r in records],
                    'errors': errors, 'deleted': deleted,
                    'default_id': P.default_persona_id(personas_dir) if kind == 'personas' else None}

    @router.get('/studio/{kind}/{identity}')
    def detail(kind: str, identity: str):
        root, loader, _, _, slots = scope(kind)
        with S.SETTINGS_LOCK:
            return view(kind, load_record(loader, root, identity), slots)

    @router.put('/studio/{kind}/{identity}')
    def save(kind: str, identity: str, body: dict = Body(...)):
        root, loader, validate, label, slots = scope(kind)
        fields = body.get('fields')
        if (not isinstance(fields, dict) or fields.keys() - set(FIELDS[kind])
                or body.keys() - {'fields', 'revision', 'duplicate_from'}):
            raise HTTPException(400, 'Invalid record fields')
        try:
            with S.SETTINGS_LOCK:
                target = path_for(root, identity)
                create = body.get('revision') is None
                old = {}
                if create:
                    if not re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', identity):
                        raise HTTPException(400, 'Use a lowercase ID with letters, numbers, underscores or hyphens')
                    trash = S.checked_file(root, '.deleted', write=True)
                    if os.path.lexists(target) or os.path.lexists(path_for(trash, identity)):
                        raise HTTPException(409, 'Record ID already exists or is reserved by a deleted record')
                    source = body.get('duplicate_from')
                    if source is not None:
                        if not isinstance(source, str):
                            raise HTTPException(400, 'Invalid duplicate source')
                        old = load_record(loader, root, source).raw
                else:
                    current = load_record(loader, root, identity)
                    expected(current, body['revision'])
                    old = current.raw
                merged = dict(old)
                for key, value in fields.items():
                    if key == 'artwork':
                        A.validate_slots(value, slots)
                    elif key == 'v2_metadata':
                        V.inert(value)
                    elif key in LIST_FIELDS:
                        if not isinstance(value, list) or len(value) > 80:
                            raise ValueError(f'Invalid list for {key}')
                        if key != 'initial_messages' and not all(isinstance(v, str) and v.strip() for v in value):
                            raise ValueError(f'Invalid value in {key}')
                    elif value is not None and not isinstance(value, str):
                        raise ValueError(f'Invalid text for {key}')
                    merged[key] = value
                if not isinstance(merged.get('name'), str) or not merged['name'].strip():
                    raise ValueError('Name is required')
                validate(identity, merged)
                for assignment in merged.get('artwork', {}).values():
                    if assignment and not os.path.isfile(A.object_path(threads_dir, assignment['digest'])):
                        raise ValueError('Artwork object is missing')
                text = yaml.safe_dump(merged, allow_unicode=True, sort_keys=False)
                S.validate_size(text, S.MAX_YAML_DOC_BYTES, label)
                os.makedirs(root, exist_ok=True)
                backup = None if create else S.backup_file(target, backups_dir, kind=label)
                S.atomic_write_text(target, text)
                return {**view(kind, load_record(loader, root, identity), slots), 'backup': backup}
        except (S.SettingsError, ValueError, TypeError, OverflowError, RecursionError) as e:
            raise HTTPException(400, str(e)) from None
        except OSError:
            raise HTTPException(500, 'Record could not be saved') from None

    @router.post('/studio/{kind}/{identity}/delete')
    def delete(kind: str, identity: str, body: dict = Body(...)):
        root, loader, _, label, _ = scope(kind)
        try:
            with S.SETTINGS_LOCK:
                expected(load_record(loader, root, identity), body.get('revision'))
                target = path_for(root, identity)
                trash = S.checked_file(root, '.deleted', write=True)
                os.makedirs(trash, exist_ok=True)
                destination = S.checked_file(trash, os.path.basename(target), write=True)
                if os.path.lexists(destination):
                    raise HTTPException(409, 'Deleted record already exists')
                backup = S.backup_file(target, backups_dir, kind=label)
                os.rename(target, destination)
                return {'backup': backup, 'ok': True}
        except S.SettingsError as e:
            raise HTTPException(400, str(e)) from None
        except OSError:
            raise HTTPException(500, 'Record could not be moved to deleted files') from None

    @router.post('/studio/{kind}/restore')
    def restore(kind: str, body: dict = Body(...)):
        root, _, _, label, _ = scope(kind)
        name = body.get('name')
        if not isinstance(name, str) or not name.endswith(('.yaml', '.yml')):
            raise HTTPException(400, 'Invalid deleted filename')
        try:
            with S.SETTINGS_LOCK:
                trash = S.checked_file(root, '.deleted', write=True)
                source = S.checked_file(trash, name, write=True)
                identity = os.path.splitext(name)[0]
                if not os.path.isfile(source):
                    raise HTTPException(404, 'Deleted record not found')
                if os.path.lexists(path_for(root, identity)):
                    raise HTTPException(409, 'An active record already uses this ID')
                target = S.checked_file(root, name, write=True)
                S._validated_backup_text(source, label, target)
                os.rename(source, target)
                return {'id': identity, 'ok': True}
        except S.SettingsError as e:
            raise HTTPException(400, str(e)) from None
        except OSError:
            raise HTTPException(500, 'Record could not be restored') from None

    @router.post('/studio/personas/{identity}/default')
    def default(identity: str):
        try:
            with S.SETTINGS_LOCK:
                load_record(P.load_persona, personas_dir, identity)
                S.atomic_write_text(S.checked_file(personas_dir, '.default-persona', write=True), identity)
            return {'default_id': identity}
        except (S.SettingsError, OSError):
            raise HTTPException(500, 'Default persona could not be saved') from None

    return router
