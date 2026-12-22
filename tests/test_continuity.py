"""Isolated revision, compatibility and outgoing request checks."""
import json
from pathlib import Path
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio_fixture import H, StudioFixture


class Continuity(StudioFixture, unittest.TestCase):
    def start(self):
        self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Original pilot'})
        self.save('personas', 'crew', {'name': 'Crew', 'description': 'Original crew'})
        self.prompt.write_text('Original global', encoding='utf8')
        self.request = {'character_id': 'pilot', 'persona_id': 'crew', 'messages': [{'role': 'user', 'content': 'Test'}]}
        result = self.call('POST', '/chat', json=self.request)
        self.request['thread_id'] = result['thread_id']
        self.path = '/threads/' + result['thread_id']
        self.file = Path(self.threads, result['thread_id'] + '.jsonl')
        return result['binding']['active_binding']

    def test_refresh(self):
        first = self.start()
        self.prompt.write_text('New global', encoding='utf8')
        for kind, ident, field in [('characters', 'pilot', 'instruction'), ('personas', 'crew', 'description')]:
            rev = self.call('GET', f'/studio/{kind}/{ident}')['revision']
            self.save(kind, ident, {field: 'New text'}, revision=rev)
        self.call('POST', '/chat', json=self.request)
        self.assertEqual(self.calls[0][0], self.calls[-1][0])
        change = {'part': 'global'}
        preview = self.call('POST', self.path+'/binding', json=change)
        apply = dict(change, expected=first, confirm=preview['candidate'])
        self.call('POST', self.path+'/binding', json=apply)
        self.assertEqual(self.http.post('/api'+self.path+'/binding', headers=H, json=apply).status_code, 409)
        self.call('POST', '/chat', json=self.request)
        self.assertIn('New global', self.calls[-1][0]['content'])
        self.assertNotIn('New text', self.calls[-1][0]['content'])
        turns = self.call('GET', self.path)['messages']
        self.assertEqual([m['binding_ref'] for m in turns], [first]*4 + [preview['candidate']]*2)

    def test_rebind_and_explicit_empty(self):
        first = self.start()
        self.save('characters','second',{'name':'Second','instruction':'Speak as {{char}} to {{user}}'})
        def apply(body):
            url = self.path + '/binding'
            preview = self.call('POST',url,json=body)
            self.call('POST',url,json=dict(body,expected=preview['expected'],confirm=preview['candidate']))
        apply({'part':'character','id':'second'})
        apply({'part':'overrides','values':{'system_prompt':'','temperature':0,'max_tokens':64}})
        self.request['character_id']='second'
        preview=self.call('POST','/chat/inspect',json=dict(self.request,generation={'temperature':1.2}))
        self.assertEqual(preview['payload']['temperature'],1.2)
        self.assertEqual(preview['payload']['max_tokens'],64)
        self.assertNotIn('Original global',preview['payload']['messages'][0]['content'])
        self.assertIn('Speak as Second to Crew',preview['payload']['messages'][0]['content'])
        self.call('POST','/chat',json=self.request)
        stored=self.call('GET',self.path)
        self.assertEqual(stored['messages'][0]['binding_ref'],first)
        self.assertEqual(stored['meta']['binding_revisions'][first]['character']['id'],'pilot')
        self.assertEqual(stored['messages'][-1]['binding_ref'],stored['meta']['active_binding'])

    def test_inspect_send_and_budget(self):
        self.start()
        original = self.file.read_bytes()
        req = dict(self.request, generation={'top_p': 0.8, 'stop': ['END'], 'max_tokens': 20, 'context_limit': 155})
        preview = self.call('POST', '/chat/inspect', json=req)
        self.assertTrue(preview['excluded'])
        self.assertEqual(self.file.read_bytes(), original)
        self.call('POST', '/chat', json=dict(req, inspected=preview['payload_revision']))
        self.assertEqual(preview['payload']['messages'], self.calls[-1])
        self.assertEqual(len(self.call('GET', self.path)['messages']), 4)
        req['generation']['context_limit'] = 64
        self.assertEqual(self.http.post('/api/chat', headers=H, json=req).status_code, 400)
        self.assertEqual(len(self.call('GET', self.path)['messages']), 4)

    def test_legacy(self):
        self.start()
        rows = list(map(json.loads, self.file.read_text(encoding='utf8').splitlines()))
        del rows[0]['binding_revisions'], rows[0]['active_binding']
        for msg in rows[1:]: del msg['binding_ref']
        self.file.write_text('\n'.join(map(json.dumps, rows))+'\n', encoding='utf8')
        original = self.file.read_bytes()
        self.call('GET', self.path)
        self.assertEqual(self.http.post('/api/chat', headers=H, json=self.request).status_code, 409)
        review = self.call('POST', self.path+'/binding', json={'part':'initialize'})
        self.assertEqual(self.file.read_bytes(), original)
        self.call('POST', self.path+'/binding', json={'part':'initialize','expected':None,'confirm':review['candidate']})
        self.assertEqual(self.call('GET', self.path)['messages'], rows[1:])
        rows[0]['active_binding'] = 'broken'
        self.file.write_text('\n'.join(map(json.dumps, rows)), encoding='utf8')
        self.assertEqual(self.http.get('/api'+self.path, headers=H).status_code, 500)

    def test_active_binding_preserves_original_artwork_and_message_attribution(self):
        from studio_fixture import raster

        def avatar(color):
            digest = self.call('POST', '/artwork', content=raster(color=color),
                               headers=H | {'Content-Type': 'application/octet-stream'})['digest']
            return dict(digest=digest, fit='cover', aspect='1:1', x=50, y=50, zoom=100)

        original, latest = avatar('red'), avatar('blue')
        self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Original',
                                          'artwork': {'avatar': original}})
        req = {'character_id': 'pilot', 'messages': [{'role': 'user', 'content': 'First'}]}
        first = self.call('POST', '/chat', json=req)
        first_ref = first['binding']['active_binding']
        path = '/threads/' + first['thread_id']
        self.save('characters', 'relief', {'name': 'Relief', 'instruction': 'New', 'artwork': {'avatar': latest}})
        change = {'part': 'character', 'id': 'relief'}
        preview = self.call('POST', path+'/binding', json=change)
        self.call('POST', path+'/binding', json={**change, 'expected': first_ref, 'confirm': preview['candidate']})
        self.call('POST', '/chat', json={**req, 'character_id': 'relief', 'thread_id': first['thread_id']})
        saved = self.call('GET', path)
        meta = saved['meta']
        self.assertEqual(meta['character_id'], 'pilot')
        self.assertEqual(meta['artwork']['character_avatar'], original['digest'])
        self.assertEqual(meta['active_binding'], preview['candidate'])
        snapshots = [meta['binding_revisions'][m['binding_ref']]['character'] for m in saved['messages']]
        self.assertEqual([(s['id'], s['art']['character_avatar']) for s in snapshots],
                         [('pilot', original['digest'])]*2 + [('relief', latest['digest'])]*2)
        self.assertEqual(self.call('GET', '/threads')['threads'][0]['character_id'], 'relief')

    def test_sampler_precedence_and_mode_defaults(self):
        ref = self.start()
        self.assertEqual(self.controls[-1]['max_tokens'], 1024)
        self.call('POST', '/chat', json={'messages': self.request['messages']})
        self.assertEqual(self.controls[-1]['max_tokens'], 512)
        self.assertEqual(self.controls[-1]['temperature'], 0.7)
        change = {'part': 'overrides', 'values': {'temperature': 0, 'max_tokens': 80, 'top_p': 0.8}}
        preview = self.call('POST', self.path+'/binding', json=change)
        self.call('POST', self.path+'/binding', json={**change, 'expected': ref, 'confirm': preview['candidate']})
        req = dict(self.request, generation={'temperature': 0.4, 'max_tokens': 40, 'top_p': 0.4},
                   temperature=0.6, max_tokens=60)
        checked = self.call('POST', '/chat/inspect', json=req)
        self.call('POST', '/chat', json={**req, 'inspected': checked['payload_revision']})
        self.assertEqual(self.controls[-1], {'temperature': 0.6, 'max_tokens': 60, 'top_p': 0.4})

    def test_alternate_greeting_only_applies_to_opening(self):
        self.save('characters', 'pilot', {'name': 'Pilot', 'instruction': 'Original',
                                          'alternate_greetings': ['Welcome {{user}}']})
        req = {'character_id': 'pilot', 'messages': [{'role': 'user', 'content': 'First'}],
               'generation': {'alternate_greeting': 0}}
        first = self.call('POST', '/chat', json=req)
        self.assertEqual(self.calls[-1][1], {'role': 'assistant', 'content': 'Welcome the user'})
        followup = dict(req, thread_id=first['thread_id'])
        path = '/threads/' + first['thread_id']
        for endpoint, body in [('/chat', followup), ('/chat/inspect', followup),
                               (path+'/binding', {'part': 'overrides', 'values': req['generation']})]:
            rejected = self.http.post('/api'+endpoint, headers=H, json=body)
            self.assertEqual(rejected.status_code, 400)
            self.assertIn('before the first turn', rejected.json()['detail'])
        self.assertEqual(len(self.call('GET', path)['messages']), 2)
        self.call('POST', '/chat', json=dict(followup, generation={}))
        self.assertNotIn('Welcome the user', [m['content'] for m in self.calls[-1]])


if __name__ == '__main__': unittest.main()
