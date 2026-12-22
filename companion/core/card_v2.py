"""Character Card V2, strict UTF-8 JSON or PNG tEXt/chara. No extension execution."""
import base64
import json
import struct
import zlib

from companion.core import artwork as A

PNG = b'\x89PNG\r\n\x1a\n'
LIMIT = 16384
TEXT = {'name':'name','description':'description','personality':'personality','scenario':'scenario','mes_example':'example_dialogue','creator_notes':'notes','system_prompt':'system_prompt','post_history_instructions':'post_history_instructions'}


def chunks(image):
    if not image.startswith(PNG) or len(image) > A.LIMIT: raise ValueError('Expected bounded PNG artwork')
    i = 8
    while i+12 <= len(image):
        size, kind = struct.unpack_from('>I4s', image, i)
        end = i+12+size
        if end > len(image) or zlib.crc32(image[i+4:end-4]) != int.from_bytes(image[end-4:end], 'big'): raise ValueError('Invalid PNG chunk')
        yield kind, image[i+8:end-4], image[i:end]
        i = end
        if kind == b'IEND':
            if i != len(image) or size: raise ValueError('Unexpected PNG trailer')
            return
    raise ValueError('Incomplete PNG')


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',',':')).encode('utf8')


def inert(data):
    if not isinstance(data, dict) or data.keys() - {'creator','character_version','extensions','character_book'}: raise ValueError('Invalid interoperability metadata')
    if not isinstance(data.get('extensions', {}), dict) or not isinstance(data.get('character_book', {}), dict) or not all(isinstance(data.get(k,''),str) for k in ('creator','character_version')): raise ValueError('Invalid V2 metadata type')
    if len(encoded(data)) > LIMIT//2: raise ValueError('Inert metadata exceeds 8 KiB')
    def depth(x, n=0):
        if n>20: raise ValueError('Card metadata nested too deeply')
        for child in x.values() if isinstance(x,dict) else x if isinstance(x,list) else (): depth(child,n+1)
    depth(data)


def decode(raw):
    image = raw.startswith(PNG)
    if image:
        text = None
        for kind, data, _ in chunks(raw):
            if kind==b'tEXt' and data[:6].lower()==b'chara\0':
                if text is not None or len(data)-6 > 4*((LIMIT+2)//3): raise ValueError('Duplicate or oversized chara payload')
                text = base64.b64decode(data[6:],validate=True)
        if text is None: raise ValueError('Missing PNG tEXt/chara V2 metadata')
    else: text = raw
    if len(text)>LIMIT: raise ValueError('Card JSON exceeds 16 KiB')
    def unique(pairs):
        result=dict(pairs)
        if len(result)!=len(pairs): raise ValueError('Duplicate card JSON key')
        return result
    doc=json.loads(text.decode('utf-8-sig'),object_pairs_hook=unique)
    if not isinstance(doc,dict) or doc.get('spec')!='chara_card_v2' or doc.get('spec_version')!='2.0' or not isinstance(doc.get('data'),dict): raise ValueError('Expected chara_card_v2 version 2.0')
    d=doc['data']; fields={}
    for source,target in TEXT.items():
        value = d.get(source) if source == 'name' else d.get(source, '')
        if not isinstance(value, str): raise ValueError('Expected text: '+source)
        fields[target] = value
    for key in ('tags','alternate_greetings'):
        vals = d.get(key, [])
        if not isinstance(vals, list) or len(vals)>80 or not all(isinstance(v, str) for v in vals): raise ValueError('Invalid '+key)
        fields[key] = [v for v in vals if v.strip()]
    first=d.get('first_mes', '')
    if not isinstance(first,str) or not fields['name'].strip(): raise ValueError('Invalid name or first_mes')
    fields['initial_messages']=[{'author':'ai','content':first}] if first.strip() else []
    fields['instruction']='Portray {{char}}.'
    meta = {'creator': d.get('creator', ''), 'character_version': d.get('character_version', ''),
            'extensions': d.get('extensions', {})}
    if 'character_book' in d: meta['character_book'] = d['character_book']
    inert(meta)
    fields['v2_metadata']=meta
    return fields, image


def export(raw):
    meta=raw.get('v2_metadata') or {}; inert(meta)
    d={k:raw.get(v) or '' for k,v in TEXT.items()}
    d.update(creator='',character_version='',extensions={}); d.update(meta)
    d.update(first_mes=next((m['content'] for m in raw.get('initial_messages') or [] if m['author']=='ai'),''),alternate_greetings=raw.get('alternate_greetings') or [], tags=raw.get('tags') or [])
    return encoded({'spec':'chara_card_v2','spec_version':'2.0','data':d})


def embed(image, card):
    data=b'chara\0'+base64.b64encode(card); tag=b'tEXt'+data
    chunk=struct.pack('>I',len(data))+tag+struct.pack('>I',zlib.crc32(tag))
    out=bytearray(PNG)
    for kind, _, original in chunks(image):
        if kind==b'IEND': out.extend(chunk)
        if kind in (b'IHDR',b'PLTE',b'tRNS',b'IDAT',b'IEND',b'sRGB',b'gAMA',b'acTL',b'fcTL',b'fdAT'): out.extend(original)
    if len(out)>A.LIMIT: raise ValueError('Export exceeds artwork size limit')
    return bytes(out)
