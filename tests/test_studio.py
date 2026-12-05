"""Isolated Batch 2 tests: persisted configuration, safe artwork and inference contract."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion.core import artwork, characters, paths, personas, threads
from companion.routers.chat import create_chat_router
from companion.routers.settings import create_settings_router
from companion.routers.studio import create_studio_router
from companion.routers.threads import create_threads_router

H = {'X-Auth-Token': 'fixture'}


def raster(size=(8, 8), color='green'):
    buf = BytesIO()
    Image.new('RGB', size, color).save(buf, 'PNG')
    return buf.getvalue()


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cards, self.personas, self.threads, self.backups = [str(self.root / n) for n in ('cards', 'personas', 'threads', 'backups')]
        self.prompt = self.root / 'system_prompt.md'
        cfg = {'env': {'ui_auth_token': 'fixture'}, 'paths': {'system_prompt': str(self.prompt)}}
        self.calls = []

        class Provider:
            def chat(_, messages, **kwargs):
                self.calls.append(messages)
                return {'choices': [{'message': {'content': 'Fixture response'}}]}

        app = FastAPI()
        app.include_router(create_studio_router(cfg, self.cards, self.personas, self.threads, self.backups))
        app.include_router(create_chat_router(cfg, Provider(), self.cards, self.personas, self.threads))
        app.include_router(create_settings_router(cfg, self.cards, self.personas, self.backups))
        app.include_router(create_threads_router(cfg, self.threads))
        self.http = self.enterContext(TestClient(app))

    def call(self, method, path, **kwargs):
        return self.http.request(method, '/api' + path, headers=H, **kwargs).raise_for_status().json()

    def save(self, kind, identity, fields, **kwargs):
        return self.call('PUT', f'/studio/{kind}/{identity}', json={'fields': fields, **kwargs})

    def test_lifecycle_and_default_and_global_prompt(self):
        record = self.save('characters', 'pilot', {'name': 'Pilot', 'display_name': 'Station pilot', 'instruction': 'Fly the ship', 'system_prompt': 'Deferred override'})
        self.save('personas', 'engineer', {'name': 'Engineer', 'description': 'Keeps the engines running', 'instructions': 'Deferred persona instructions'})
        self.call('POST', '/studio/personas/engineer/default')
        self.assertEqual(self.call('GET', '/studio/personas')['default_id'], 'engineer')
        self.assertFalse(self.call('GET', '/settings/system-prompt')['is_set'])
        self.call('PUT', '/settings/system-prompt', json={'content': 'Global fixture instruction'})
        message = {'character_id': 'pilot', 'messages': [{'role': 'user', 'content': 'Hello'}]}
        reply = self.call('POST', '/chat', json=message)
        self.assertEqual(reply['binding']['character_snapshot']['display_name'], 'Station pilot')
        self.assertEqual(reply['binding']['persona_id'], 'engineer')
        self.assertTrue(self.calls[0][0]['content'].startswith('Global fixture instruction\n\nFly the ship'))
        self.assertNotIn('Deferred', self.calls[0][0]['content'])
        old = self.call('PUT', '/settings/system-prompt', json={'content': ''})['backup']
        self.call('POST', '/chat', json=message)
        self.assertTrue(self.calls[1][0]['content'].startswith('Fly the ship'))
        blank = self.call('POST', '/settings/restore', json={'backup': old})['previous_backup']
        self.call('POST', '/settings/restore', json={'backup': blank})
        self.assertEqual(self.call('GET', '/settings/system-prompt')['content'], '')
        update = self.save('characters', 'pilot', {'display_name': 'Renamed'}, revision=record['revision'])
        self.assertTrue(update['backup'])
        endpoint = '/api/studio/characters/pilot'
        stale = self.http.put(endpoint, headers=H, json={'revision': record['revision'], 'fields': {'name': 'Stale'}})
        self.assertEqual(stale.status_code, 409)
        self.save('characters', 'second', {'name': 'Copy'}, duplicate_from='pilot')
        self.assertEqual(self.call('GET', '/studio/characters/second')['fields']['instruction'], 'Fly the ship')
        self.call('POST', '/studio/characters/pilot/delete', json={'revision': update['revision']})
        self.assertEqual(self.http.get(endpoint, headers=H).status_code, 404)
        self.assertEqual(self.http.put(endpoint, headers=H, json={'fields': {'name': 'Other', 'instruction': 'other'}}).status_code, 409)
        self.call('POST', '/studio/characters/restore', json={'name': 'pilot.yaml'})
        self.assertEqual(self.call('GET', '/studio/characters/pilot')['fields']['display_name'], 'Renamed')
        historic = threads.get_thread(reply['thread_id'], self.threads)
        self.assertEqual(historic.meta['character_snapshot']['display_name'], 'Station pilot')

    def test_managed_upload_assignments_and_limits(self):
        url = '/api/artwork'
        headers = H | {'Content-Type': 'application/octet-stream'}
        self.assertEqual(self.http.post(url, content=raster()).status_code, 401)
        self.assertEqual(self.http.post(url, headers=headers, content=raster((4097, 1))).status_code, 400)
        self.assertEqual(self.http.post(url, headers=headers, content=b'\x89PNG\r\n\x1a\ninvalid').status_code, 400)
        self.assertEqual(self.http.post(url, headers=headers, content=b'0' * (artwork.LIMIT + 1)).status_code, 413)
        anim = BytesIO()
        frames = [Image.new('RGB', (3, 3), (i, i, i)) for i in range(121)]
        frames[0].save(anim, 'GIF', save_all=True, append_images=frames[1:], duration=20)
        self.assertEqual(self.http.post(url, headers=headers, content=anim.getvalue()).status_code, 400)
        original = raster()
        digest = self.http.post(url, headers=headers, content=original).raise_for_status().json()['digest']
        self.assertEqual(self.http.get(f'{url}/{digest}', headers=H).content, original)
        asset = {'digest': digest, 'aspect': '1:1', 'fit': 'cover', 'x': 50, 'y': 50, 'zoom': 150}
        self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Fly', 'artwork': {'background': asset, 'avatar': asset}})
        self.save('personas', 'operator', {'name': 'Operator', 'artwork': {'avatar': asset}})
        t = threads.create_thread(characters.load_card('pilot', self.cards), personas.load_persona('operator', self.personas), threads_dir=self.threads)
        self.assertIsNone(t.meta['artwork']['display'])
        self.assertEqual(t.meta['artwork']['background'], digest)
        self.assertEqual(t.meta['artwork']['persona_avatar'], digest)

    @unittest.skipUnless(os.name == 'nt', 'Windows extended-length path spelling')
    def test_mixed_windows_realpath_spelling_preserves_containment(self):
        root = str(self.root.resolve())
        prefix = '\\\\?\\'
        descendant = prefix + str(self.root / 'artwork')
        with patch.object(paths.os.path, 'realpath', side_effect=[root, descendant]):
            self.assertEqual(paths.contained_path(root, 'artwork'), descendant)
        with patch.object(paths.os.path, 'realpath', side_effect=[str(self.root / 'thread.jsonl'), prefix + str(self.root / 'thread.jsonl')]):
            self.assertEqual(threads._lock_key('thread.jsonl'), threads._lock_key('thread.jsonl'))
        for escaped in (prefix + root, prefix + root + '-sibling\\artwork', prefix + 'Z:\\artwork'):
            with (patch.object(paths.os.path, 'realpath', side_effect=[root, escaped]),
                  self.assertRaises(ValueError)):
                paths.contained_path(root, 'artwork')

    @unittest.skipUnless(os.name == 'nt', 'Windows rename errors')
    def test_transient_windows_replace_reuses_same_temporary_file(self):
        target = self.root / 'record.jsonl'
        target.write_bytes(b'committed\n')
        real_replace = os.replace
        calls = []

        def replace(source, destination):
            calls.append(source)
            self.assertEqual(target.read_bytes(), b'committed\n')
            if len(calls) == 1:
                raise OSError(13, 'fixture: sharing violation', source, 32)
            return real_replace(source, destination)

        with patch.object(threads.os, 'replace', side_effect=replace):
            threads._write_atomic(str(target), [{'fixture': True}])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(Path(calls[0]).parent, self.root)
        self.assertFalse(Path(calls[0]).exists())
        self.assertEqual(target.read_bytes(), b'{"fixture": true}\n')

    def test_atomic_publication_concurrency_and_orphan_policy(self):
        original = raster()
        digest = hashlib.sha256(original).hexdigest()
        with ThreadPoolExecutor(max_workers=8) as pool:
            observed = list(pool.map(lambda _: artwork.publish(original, self.threads), range(32)))
        folder = Path(self.threads) / 'artwork'
        self.assertEqual(set(observed), {digest})
        self.assertEqual(list(folder.iterdir()), [folder / digest])
        self.assertEqual((folder / digest).read_bytes(), original)
        self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Pilot'})
        self.save('personas', 'crew', {'name': 'Crew'})
        (Path(self.cards) / 'face.png').write_bytes(raster(color='red'))
        card, persona = characters.load_card('pilot', self.cards), personas.load_persona('crew', self.personas)
        card.raw['avatar'] = 'face.png'
        with patch.object(threads, '_write_atomic', side_effect=threads.ThreadWriteError('fixture failure')):
            with self.assertRaises(threads.ThreadWriteError):
                threads.create_thread(card, persona, thread_id='failed', threads_dir=self.threads)
        self.assertFalse((Path(self.threads) / 'failed.jsonl').exists())
        self.assertEqual(len(list(folder.iterdir())), 2)  # safe residual, not collected


if __name__ == '__main__':
    unittest.main()
