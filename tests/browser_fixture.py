"""Synthetic, isolated HTTP fixture for tests/browser_smoke.cjs."""
import math
import os
from pathlib import Path
import socket
import struct
import sys
from threading import Thread
from unittest.mock import patch
import zlib

from fastapi import FastAPI, HTTPException
import uvicorn
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion.core import characters, personas, threads
from companion.server import create_app

TOKEN = 'browser-fixture-token'


def artwork(path, portrait=None):
    """Original pixel artwork, not an external asset or a real character record."""
    width, height = 240, 320
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            if portrait:
                # Two original pixel-art crew badges: pilot with goggles / helmeted operator.
                u, v = x // 10, y // 10
                pilot = portrait == 'pilot'
                color = (32 + v, 36, 77 + u) if pilot else (18, 65 + u, 79 + v)
                if (u - 12)**2 + (v - 13)**2 < 86:
                    color = (106, 57, 86) if pilot else (218, 169, 70)
                if 6 <= u <= 17 and 9 <= v <= 19:
                    color = (245, 172, 125) if pilot else (137, 85, 68)
                    if v in (11, 12): color = (73, 217, 222) if pilot else (37, 49, 80)
                    if v == 17 and 10 <= u <= 14: color = (125, 68, 76)
                if v > 20 and abs(u-12) < (v-18): color = (102, 88, 177) if pilot else (222, 139, 56)
                rows.extend(color); continue
            # Relay station at dusk: dithered sky, a ringed planet and mountain ridges.
            u, v = x // 3, y // 3
            color = (23 + v, 25 + v // 2, 60 + v // 2)
            if (u * 71 + v * 137) % 457 == 0: color = (217, 221, 234)
            dx, dy = u - 48, v - 36
            if dx * dx + dy * dy < 16 ** 2:
                color = (234 - (v // 3 % 3) * 14, 162 - v % 9, 121 + v % 8)
            if abs(dx * .29 + dy) < 2 and abs(dx) < 26: color = (242, 206, 161)
            if v > 65 + 6 * math.sin(u * .12) + 4 * math.cos(u * .3): color = (78, 72, 112)
            if v > 73 + 9 * math.sin(u * .09): color = (41, 49, 81)
            if v > 87 - 6 * math.cos(u * .08): color = (22, 35, 52)
            if 16 <= u <= 23 and 71 < v < 89: color = (28, 32, 46)
            if abs(u - 20) < 12 and 63 < v < 72 and v < 74 - .055 * (u-20)**2: color = (118, 172, 173)
            if u == 20 and 56 <= v <= 68: color = (246, 176, 126)
            rows.extend(color)

    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))

    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 2, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def seed(root):
    for name in ('cards', 'personas', 'threads'):
        (root / name).mkdir()
    artwork(root / 'cards' / 'radar.png')
    artwork(root / 'cards' / 'pilot.png', 'pilot')
    artwork(root / 'personas' / 'operator.png', 'operator')
    for key, name, bg in (('aurora', 'Aurora', 'radar.png'), ('beacon', 'Beacon', None)):
        (root / 'cards' / f'{key}.yaml').write_text(yaml.safe_dump({
            'name': name, 'tagline': 'Field console / orbital survey', 'instruction': 'Synthetic test character.',
            'avatar': 'pilot.png' if bg else None, 'background': bg}), encoding='utf-8')
    (root / 'personas' / 'default.yaml').write_text('name: Operator\navatar: operator.png\ndescription: Test operator\n', encoding='utf-8')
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


def serve(root, listener):
    port = listener.getsockname()[1]
    os.environ['ALLOW_KEY_DISCOVERY'] = '0'
    config = {'paths': {'data': str(root), 'system_prompt': str(root / 'system_prompt.md')}, 'env': {'ui_auth_token': TOKEN, 'host': '127.0.0.1', 'port': port},
              'inference': {'mode': 'explicit', 'explicit': {'host': '127.0.0.1', 'port': port}}}
    outer = FastAPI()

    @outer.get('/v1/models')
    def models():
        return {'data': [{'id': 'fixture-model'}]}

    @outer.post('/v1/chat/completions')
    def completions(body: dict):
        if body['messages'][-1]['content'] == 'Trigger a fixture provider failure':
            raise HTTPException(503, 'Fixture provider unavailable')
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
    root, mode = Path(sys.argv[1]).resolve(), sys.argv[2]
    marker = root / '.browser-fixture'
    if mode == 'seed' and not any(root.iterdir()):
        seed(root)
        marker.touch(exist_ok=False)
    elif mode != 'reopen' or not marker.is_file():
        raise SystemExit('Expected an empty or previously seeded browser fixture directory')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        with (patch.object(characters, 'default_cards_dir', return_value=str(root / 'cards')),
              patch.object(personas, 'default_personas_dir', return_value=str(root / 'personas')),
              patch.object(threads, 'default_threads_dir', return_value=str(root / 'threads'))):
            serve(root, sock)
