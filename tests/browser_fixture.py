"""Synthetic, isolated HTTP fixture for tests/browser_smoke.cjs."""
import math
import os
from pathlib import Path
import socket
import struct
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
import zlib

from fastapi import FastAPI
import uvicorn
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion.core import characters, personas, threads
from companion.server import create_app

TOKEN = 'browser-fixture-token'


def artwork(path):
    """Synthetic radar image, not an external asset or a real character record."""
    width, height = 240, 320
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            d = math.hypot(x - 120, y - 147)
            ball = math.hypot(x - 105, y - 117)
            grid = 16 if x % 20 == 0 or y % 20 == 0 else 0
            beam = 75 if 0 < (x - 120) * .79 + y - 147 < 2 and d < 96 else 0
            ring = 58 if 1 < d < 100 and d % 24 < 1.5 else 0
            glow = max(0, int(150 - ball * 11))
            rows.extend((9 + glow // 4 + ring // 5, 22 + grid + beam + ring + glow, 13 + ring // 2 + glow // 4))

    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))

    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 2, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def serve(root, listener):
    for name in ('cards', 'personas', 'threads'):
        (root / name).mkdir()
    artwork(root / 'cards' / 'radar.png')
    for key, name, bg in (('aurora', 'Aurora', 'radar.png'), ('beacon', 'Beacon', None)):
        (root / 'cards' / f'{key}.yaml').write_text(yaml.safe_dump({
            'name': name, 'tagline': 'Field console / orbital survey', 'instruction': 'Synthetic test character.',
            'background': bg}), encoding='utf-8')
    (root / 'personas' / 'default.yaml').write_text('name: Operator\ndescription: Test operator\n', encoding='utf-8')
    persona = personas.load_persona('default', str(root / 'personas'))
    for key, identifier, count in (('aurora', 'fixture-long', 24), ('beacon', 'fixture-short', 4)):
        card = characters.load_card(key, str(root / 'cards'))
        threads.create_thread(card, persona, threads_dir=str(root / 'threads'), thread_id=identifier)
        for index in range(count):
            text = (f'Survey log {index + 1:02d} — {card.name}. Signal restored on the north relay. '
                    'Check the transverse antenna before bringing the second channel online.\n'
                    '*Telemetry is nominal.* The transcript must remain readable while the console keeps receiving field reports.')
            threads.append_message(identifier, 'user' if index % 2 == 0 else 'assistant', text,
                                   model='fixture-model', threads_dir=str(root / 'threads'))
    port = listener.getsockname()[1]
    os.environ['ALLOW_KEY_DISCOVERY'] = '0'
    config = {'paths': {'data': str(root)}, 'env': {'ui_auth_token': TOKEN, 'host': '127.0.0.1', 'port': port},
              'inference': {'mode': 'explicit', 'explicit': {'host': '127.0.0.1', 'port': port}}}
    outer = FastAPI()

    @outer.get('/v1/models')
    def models():
        return {'data': [{'id': 'fixture-model'}]}

    @outer.post('/v1/chat/completions')
    def completions(body: dict):
        return {'model': body.get('model') or 'fixture-model', 'choices': [{'message': {'role': 'assistant',
                'content': 'Fixture reply: *signal acknowledged*. <img src="https://invalid.example/tracker">'}}]}

    outer.mount('/', create_app(config))
    print(f'FIXTURE_PORT={port}', flush=True)
    server = uvicorn.Server(uvicorn.Config(outer, log_level='error'))

    def stop_on_eof():
        sys.stdin.read()
        server.should_exit = True

    Thread(target=stop_on_eof, daemon=True).start()
    server.run(sockets=[listener])


if __name__ == '__main__':
    with TemporaryDirectory(prefix='companion-browser-') as tmp, socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        with (patch.object(characters, 'default_cards_dir', return_value=str(Path(tmp) / 'cards')),
              patch.object(personas, 'default_personas_dir', return_value=str(Path(tmp) / 'personas')),
              patch.object(threads, 'default_threads_dir', return_value=str(Path(tmp) / 'threads'))):
            serve(Path(tmp), sock)
