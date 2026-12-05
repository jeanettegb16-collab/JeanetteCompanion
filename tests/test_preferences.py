"""Preferences regression tests; run with the project Python virtualenv."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion.routers.preferences import create_preferences_router

URL = '/api/settings/preferences'
AUTH = {'X-Auth-Token': 'test-token'}


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / 'data'
        self.file = self.root / 'preferences.json'

    def client(self):
        app = FastAPI()
        app.include_router(create_preferences_router({'paths': {'data': str(self.root)},
                                                       'env': {'ui_auth_token': AUTH['X-Auth-Token']}}))
        return self.enterContext(TestClient(app))

    def seed(self, payload):
        self.root.mkdir(exist_ok=True)
        self.file.write_bytes(payload)

    def test_auth_defaults_and_restart(self):
        c = self.client()
        self.assertEqual(c.get(URL).status_code, 401)
        self.assertEqual(c.patch(URL, json={'left': 22}).status_code, 401)
        initial = c.get(URL, headers=AUTH).json()
        self.assertEqual(initial['layout']['left'], 18)
        self.assertFalse(initial['layout']['scanlines'])
        self.assertFalse(self.file.exists())
        changed = c.patch(URL, json={'left': 22, 'focus': True}, headers=AUTH).json()
        c.patch(URL, json={'text_size': 18}, headers=AUTH).raise_for_status()
        changed['layout']['text_size'] = 18
        self.assertEqual(self.client().get(URL, headers=AUTH).json(), changed)
        self.assertEqual(json.loads(self.file.read_bytes()), changed)

    def test_known_migration_only_writes_after_patch(self):
        legacy = b'{"version":0,"layout":{"left":21,"focus":true}}'
        self.seed(legacy)
        c = self.client()
        actual = c.get(URL, headers=AUTH).json()
        self.assertEqual(actual['version'], 1)
        self.assertEqual(actual['layout']['left'], 21)
        self.assertTrue(actual['layout']['library'])
        self.assertEqual(self.file.read_bytes(), legacy)
        c.patch(URL, headers=AUTH, json={'right': 25}).raise_for_status()
        self.assertEqual(json.loads(self.file.read_bytes())['version'], 1)

    def test_unreadable_or_unknown_settings_remain_intact(self):
        c = self.client()
        for contents in (b'{bad', b'\xff', b' ' * 4097, b'{"version":2,"layout":{}}',
                         b'{"version":1,"layout":{"left":-1}}', b'{"version":true,"layout":{}}'):
            with self.subTest(contents=contents[:60]):
                self.seed(contents)
                self.assertEqual(c.get(URL, headers=AUTH).status_code, 409)
                self.assertEqual(c.patch(URL, headers=AUTH, json={'left': 22}).status_code, 409)
                self.assertEqual(self.file.read_bytes(), contents)

    def test_bad_patch_or_failed_write_does_not_replace(self):
        c = self.client()
        c.patch(URL, headers=AUTH, json={'left': 24}).raise_for_status()
        before = self.file.read_bytes()
        for payload in ({'palette': []}, {'palette': 'unknown'}, {'effects': 1}, {'measure': 20}, {'avatar_size': True}, {'left': True}, {'left': 14}, {'right': 26}, {'scanlines': 1},
                        {'text_size': '16'}, {'api_key': 'must-not-echo'}, []):
            with self.subTest(payload=payload):
                r = c.patch(URL, headers=AUTH, json=payload)
                self.assertEqual(r.status_code, 400)
                self.assertNotIn('must-not-echo', r.text)
                self.assertEqual(self.file.read_bytes(), before)
        with patch('companion.routers.preferences.atomic_write_text', side_effect=OSError):
            self.assertEqual(c.patch(URL, headers=AUTH, json={'left': 23}).status_code, 500)
        self.assertEqual(self.file.read_bytes(), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
