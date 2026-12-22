"""Isolated Batch 2 tests: persisted configuration, safe artwork and inference contract."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion.core import artwork, characters, paths, personas, threads

from studio_fixture import H, StudioFixture, raster


class StudioTests(StudioFixture, unittest.TestCase):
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
        self.assertTrue(self.calls[0][0]['content'].startswith('Global fixture instruction\n\nDeferred override\n\nFly the ship'))
        self.assertIn('Deferred persona instructions', self.calls[0][0]['content'])
        old = self.call('PUT', '/settings/system-prompt', json={'content': ''})['backup']
        self.call('POST', '/chat', json=message)
        self.assertTrue(self.calls[1][0]['content'].startswith('Deferred override'))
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

    def test_missing_artwork_reference_does_not_write_an_identity(self):
        record = self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Fly'})
        source = Path(self.cards, 'pilot.yaml')
        original = source.read_bytes()
        asset = dict(digest='a'*64, fit='cover', aspect='1:1', x=50, y=50, zoom=100)
        response = self.http.put('/api/studio/characters/pilot', headers=H, json={
            'revision': record['revision'], 'fields': {'artwork': {'avatar': asset}}})
        self.assertEqual(response.status_code, 400)
        self.assertIn('object is missing', response.json()['detail'])
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(self.call('GET', '/settings/backups')['backups'], [])

    def test_default_persona_falls_back_after_deletion(self):
        self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Fly'})
        fallback = self.save('personas', 'default', {'name': 'Fallback'})
        chosen = self.save('personas', 'crew', {'name': 'Crew'})
        self.call('POST', '/studio/personas/crew/default')
        req = {'character_id': 'pilot', 'messages': [{'role': 'user', 'content': 'Hello'}]}
        self.assertEqual(self.call('POST', '/chat', json=req)['binding']['persona_id'], 'crew')
        self.call('POST', '/studio/personas/crew/delete', json={'revision': chosen['revision']})
        self.assertEqual(self.call('POST', '/chat', json=req)['binding']['persona_id'], 'default')
        self.call('POST', '/studio/personas/default/delete', json={'revision': fallback['revision']})
        self.assertEqual(self.call('POST', '/chat', json=req)['binding']['persona_id'], '(none)')


class BackupLocationTests(StudioFixture, unittest.TestCase):
    def setUp(self):
        self.setup_studio_fixture(configured_backups=True)

    def test_configured_writes_and_legacy_restore_with_colliding_names(self):
        url = '/settings/system-prompt'
        self.call('PUT', url, json={'content': 'Old local prompt'})
        primary = self.root / 'configured-backups'
        backup = self.call('PUT', url, json={'content': 'New local prompt'})['backup']
        self.assertEqual((primary / backup).read_text(encoding='utf8'), 'Old local prompt')
        legacy = Path(self.backups)
        self.assertFalse(legacy.exists())
        legacy.mkdir()
        (legacy / backup).write_text('Legacy content', encoding='utf8')
        name_only = 'system~system_prompt_20000101T000000Z.md.bak'
        (legacy / name_only).write_text('Legacy unique', encoding='utf8')
        entries = self.call('GET', '/settings/backups')['backups']
        self.assertEqual({(b['name'], b.get('source')) for b in entries},
                         {(backup, None), (backup, 'legacy'), (name_only, 'legacy')})
        self.call('POST', '/settings/restore', json={'backup': backup})
        self.assertEqual(self.call('GET', url)['content'], 'Old local prompt')
        self.call('POST', '/settings/restore', json={'backup': name_only})
        self.assertEqual(self.call('GET', url)['content'], 'Legacy unique')
        result = self.call('POST', '/settings/restore', json={'backup': backup, 'source': 'legacy'})
        self.assertEqual(self.call('GET', url)['content'], 'Legacy content')
        self.assertEqual((primary / result['previous_backup']).read_text(encoding='utf8'), 'Legacy unique')
        self.assertEqual((legacy / backup).read_text(encoding='utf8'), 'Legacy content')
        card = self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Fly'})
        saved = self.save('characters', 'pilot', {'name': 'Pilot II'}, revision=card['revision'])
        self.assertTrue((primary / saved['backup']).is_file())
        self.assertFalse((legacy / saved['backup']).exists())


if __name__ == '__main__':
    unittest.main()
