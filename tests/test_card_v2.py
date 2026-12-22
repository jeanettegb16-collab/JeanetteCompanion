import base64
import io
import json
from pathlib import Path
import unittest
import sys
from PIL import Image, PngImagePlugin
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio_fixture import H, StudioFixture, raster


class Cards(StudioFixture, unittest.TestCase):
    def preview(self, data):
        return self.http.post('/api/cards/import-preview', headers={**H,'Content-Type':'application/octet-stream'}, content=data)

    def test_external_example_and_png(self):
        doc=json.loads(Path(__file__).with_name('fixtures').joinpath('character-card-utils-john.json').read_bytes())
        fields=self.preview(json.dumps(doc).encode()).raise_for_status().json()['fields']
        self.save('characters','john',fields)
        self.assertEqual(self.call('GET','/cards/john/export/json'),doc)
        doc['data'].update(extensions={'other_tool':{'script':'<script>inert</script>'}}, character_book={'entries':[],'extensions':{}})
        info=PngImagePlugin.PngInfo(); info.add_text('chara',base64.b64encode(json.dumps(doc).encode()).decode()); info.add_text('private','not for export')
        stream=io.BytesIO(); Image.new('RGB',(8,5),'gold').save(stream,'PNG',pnginfo=info)
        fields=self.preview(stream.getvalue()).raise_for_status().json()['fields']
        self.save('characters','gold',fields)
        out=self.http.get('/api/cards/gold/export/png',headers=H).raise_for_status().content
        with Image.open(io.BytesIO(out)) as image:
            image.load()
            self.assertEqual(image.size,(8,5)); self.assertNotIn('private',image.info); self.assertEqual(json.loads(base64.b64decode(image.info['chara'])),doc)
        self.assertEqual(self.http.put('/api/studio/characters/gold',headers=H,json={'fields':fields}).status_code,409)
        req={'character_id':'gold','messages':[{'role':'user','content':'hi'}]}
        prompt=json.dumps(self.call('POST','/chat/inspect',json=req)['payload']); self.assertNotIn('<script>',prompt); self.assertIn('John hates the user',prompt)

    def test_bad_cards(self):
        for data in (b'{}',b'\x89PNG\r\n\x1a\n',b'not json',raster(),b' '*18000):
            self.assertIn(self.preview(data).status_code,(400,413))
        self.assertFalse(self.call('GET','/studio/characters')['records'])

    def test_incomplete_community_card_exports_canonical_v2_fields(self):
        doc = {'spec': 'chara_card_v2', 'spec_version': '2.0', 'data': {'name': 'Pilot', 'tags': [' ', 'flight']}}
        fields = self.preview(json.dumps(doc).encode()).raise_for_status().json()['fields']
        self.save('characters', 'pilot', fields)
        exported = self.call('GET', '/cards/pilot/export/json')
        self.assertEqual(exported['spec_version'], '2.0')
        self.assertEqual(exported['data'], dict.fromkeys(
            ('description', 'personality', 'scenario', 'first_mes', 'mes_example', 'creator_notes',
             'system_prompt', 'post_history_instructions', 'creator', 'character_version'), '') |
            {'name': 'Pilot', 'alternate_greetings': [], 'tags': ['flight'], 'extensions': {}})

    def test_permissive_import_still_rejects_incorrect_types_and_limits(self):
        base = {'spec': 'chara_card_v2', 'spec_version': '2.0', 'data': {'name': 'Pilot'}}
        for key, value in [('creator_notes', None), ('first_mes', 3), ('tags', [1]), ('tags', ['']*81),
                           ('alternate_greetings', None), ('extensions', []), ('character_book', None)]:
            with self.subTest(key=key, value=value):
                doc = {**base, 'data': {**base['data'], key: value}}
                self.assertEqual(self.preview(json.dumps(doc).encode()).status_code, 400)
        self.assertEqual(self.preview(json.dumps({**base, 'spec_version': 2.0}).encode()).status_code, 400)


if __name__ == '__main__': unittest.main()
