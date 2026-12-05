"""Isolated archive and legacy-binding regressions. No developer library access."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion.core import artwork, threads
from companion.routers.threads import create_threads_router


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.library, self.archive = root / 'library', root / 'threads'
        self.library.mkdir()
        self.record = SimpleNamespace(id='pilot', raw={'name': 'Pilot', 'avatar': 'face.png'}, directory=str(self.library))
        self.original = b'\x89PNG\r\n\x1a\nfixture'  # Signature only; full decode exercised in browser.
        self.face = self.library / 'face.png'
        self.face.write_bytes(self.original)
        self.digest = hashlib.sha256(self.original).hexdigest()
        self.config = {'env': {'ui_auth_token': 'fixture'}}
        app = FastAPI()
        app.include_router(create_threads_router(self.config, str(self.archive)))
        self.client = self.enterContext(TestClient(app))
        self.headers = {'X-Auth-Token': 'fixture'}

    def create(self, tid):
        return threads.create_thread(self.record, self.record, threads_dir=str(self.archive), thread_id=tid)

    def test_historical_binding_and_authenticated_object(self):
        self.create('first')
        self.assertEqual(len(list((self.archive / 'artwork').iterdir())), 1)
        self.face.write_bytes(self.original + b'updated')
        self.record.raw['name'] = 'Renamed'
        new = self.create('second')
        self.face.unlink()
        old = threads.get_thread('first', str(self.archive)).meta
        self.assertEqual(old['persona_snapshot']['name'], 'Pilot')
        self.assertEqual(old['artwork']['character_avatar'], self.digest)
        self.assertNotEqual(new.meta['artwork']['character_avatar'], self.digest)
        url = '/api/artwork/' + self.digest
        self.assertEqual(self.client.get(url).status_code, 401)
        r = self.client.get(url, headers=self.headers)
        self.assertEqual(r.content, self.original)
        self.assertEqual(r.headers['content-type'], 'image/png')
        (self.archive / 'artwork' / self.digest).write_bytes(self.original + b'damaged')
        self.assertEqual(self.client.get(url, headers=self.headers).status_code, 404)

    def test_missing_escaped_unsupported_and_legacy(self):
        for rel in ('../library-outside.png', 'absent', 'face.png:stream'):
            self.record.raw['avatar'] = rel
            self.assertIsNone(artwork.capture(self.record, 'avatar', str(self.archive)))
        self.record.raw['avatar'] = 'face.png'
        self.face.write_bytes(b'<svg></svg>')
        t = self.create('legacy')
        self.assertIsNone(t.meta['artwork']['persona_avatar'])
        for key in ('../bad', 'F' * 64, 'a.txt', 'con', 'ab' * 33):
            with self.assertRaises(ValueError):
                artwork.object_path(str(self.archive), key)
        del t.meta['artwork']
        path = self.archive / 'legacy.jsonl'
        path.write_text(json.dumps(t.meta) + '\n', encoding='utf8')
        before = path.read_bytes()
        self.assertNotIn('artwork', self.client.get('/api/threads/legacy', headers=self.headers).json()['meta'])
        self.assertEqual(path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
