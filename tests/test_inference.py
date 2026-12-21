"""Run directly with venv\\Scripts\\python.exe tests\\test_inference.py."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from companion.core import threads
from companion.core.inference_settings import InferenceSettings
from companion.core.key_storage import CredentialError, WindowsCredentialStorage
from companion.server import create_app

AUTH = {"X-Auth-Token": "synthetic-ui-token"}
KEY = "synthetic-provider-key"
REMOTE = "https://provider.example/v1"
LOCAL = "http://127.0.0.1:1234/v1"


def config(data):
    return {"paths": {"data": str(data)},
            "env": {"ui_auth_token": AUTH["X-Auth-Token"], "host": "127.0.0.1", "port": 8600},
            "inference": {"mode": "explicit", "explicit": {"host": "127.0.0.1", "port": 61701}}}


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.config = config(self.root)
        self.record = self.root / "inference-credentials.json"
        self.enterContext(patch.dict(os.environ, {"ALLOW_KEY_DISCOVERY": "0"}))
        self.enterContext(patch.object(threads, "default_threads_dir", return_value=str(self.root / "threads")))

    def provider(self, handler):
        def request(method, url, **kwargs):
            self.assertIs(kwargs.pop("trust_env"), False)
            self.assertIs(kwargs.pop("follow_redirects"), False)
            with httpx.Client(transport=httpx.MockTransport(handler), trust_env=False) as client:
                return client.request(method, url, follow_redirects=False, **kwargs)
        self.enterContext(patch("companion.core.inference.httpx.request", side_effect=request))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
    def test_key_persists_and_is_scoped_to_exact_provider(self):
        requests = []

        def handler(req):
            requests.append((str(req.url), req.headers.get("Authorization")))
            if req.url.host == "provider.example":
                return httpx.Response(307, headers={"Location": "https://other.example/v1/models"}, text=KEY)
            return httpx.Response(200, json={"data": []})

        self.provider(handler)
        with TestClient(create_app(self.config)) as c:
            self.assertEqual(c.get("/api/settings/inference").status_code, 401)
            body = {"base_url": REMOTE, "model": "selected", "api_key": KEY}
            self.assertEqual(c.put("/api/settings/inference", json=body).status_code, 401)
            self.assertEqual(c.post("/api/settings/inference/test").status_code, 401)
            out = c.put("/api/settings/inference", headers=AUTH, json=body)
            self.assertEqual(out.status_code, 200)
            self.assertNotIn(KEY, out.text)
            self.assertTrue(out.json()["key_saved"])
            self.assertNotIn(KEY, self.record.read_text())
            blob = json.loads(self.record.read_text())["protected_key"]
            with self.assertRaises(CredentialError):
                WindowsCredentialStorage().unprotect(blob, REMOTE + "/other")
            before = self.record.read_bytes()
            bad = c.put("/api/settings/inference", headers=AUTH, json={**body, "base_url": "http://provider.example/v1"})
            self.assertEqual(bad.status_code, 400)
            self.assertNotIn(KEY, bad.text)
            self.assertEqual(before, self.record.read_bytes())

        with TestClient(create_app(self.config)) as c:
            state = c.get("/api/settings/inference", headers=AUTH).json()
            self.assertEqual(state, {"base_url": REMOTE, "model": "selected", "key_configured": True, "key_saved": True})
            out = c.put("/api/settings/inference", headers=AUTH, json={"base_url": REMOTE + "/", "model": "other"})
            self.assertTrue(out.json()["key_saved"])
            for path, method in (("/api/inference/models", "GET"), ("/api/settings/inference/test", "POST")):
                r = c.request(method, path, headers=AUTH)
                self.assertEqual(r.status_code, 502)
                self.assertNotIn(KEY, r.text)
            self.assertEqual(requests, [(REMOTE + "/models", "Bearer " + KEY),
                                        (REMOTE + "/chat/completions", "Bearer " + KEY)])
            r = c.put("/api/settings/inference", headers=AUTH, json={"base_url": REMOTE + "/other"})
            self.assertFalse(r.json()["key_saved"])
            self.assertEqual(c.get("/api/inference/models", headers=AUTH).status_code, 502)
            self.assertEqual(requests[-1], (REMOTE + "/other/models", None))
            r = c.put("/api/settings/inference", headers=AUTH, json={"base_url": "https://other.example/v1"})
            self.assertFalse(r.json()["key_configured"])
            self.assertEqual(c.get("/api/inference/models", headers=AUTH).status_code, 200)
            self.assertEqual(requests[-1], ("https://other.example/v1/models", None))

    def test_legacy_key_is_only_reused_at_its_original_base_url(self):
        keyfile = self.root / "legacy.key"
        keyfile.write_text(KEY, encoding="utf-8")
        self.config["env"]["api_key_file"] = str(keyfile)
        legacy = "http://127.0.0.1:61701/v1"
        requests = []

        def handler(req):
            requests.append(req.headers.get("Authorization"))
            return httpx.Response(200, json={"data": []})

        self.provider(handler)
        with TestClient(create_app(self.config)) as c:
            self.assertTrue(c.put("/api/settings/inference", headers=AUTH,
                                 json={"base_url": legacy}).json()["key_configured"])
        with TestClient(create_app(self.config)) as c:
            self.assertEqual(c.post("/api/settings/inference/test", headers=AUTH).json(), {"checked": "models"})
            self.assertFalse(c.put("/api/settings/inference", headers=AUTH,
                                  json={"base_url": LOCAL}).json()["key_configured"])
            self.assertEqual(c.post("/api/settings/inference/test", headers=AUTH).json(), {"checked": "models"})
            self.assertFalse(c.put("/api/settings/inference", headers=AUTH,
                                  json={"base_url": legacy}).json()["key_configured"])
            self.assertEqual(c.post("/api/settings/inference/test", headers=AUTH).json(), {"checked": "models"})
        self.assertEqual(requests, ["Bearer " + KEY, None, None])

    def test_secure_storage_failure_does_not_save_or_switch_provider(self):
        settings = InferenceSettings(self.config)
        baseline = settings.get()
        with patch.object(WindowsCredentialStorage, "protect", side_effect=CredentialError("unavailable")):
            with TestClient(create_app(self.config)) as c:
                out = c.put("/api/settings/inference", headers=AUTH,
                            json={"base_url": REMOTE, "api_key": KEY})
                self.assertEqual(out.status_code, 500)
                self.assertNotIn(KEY, out.text)
                self.assertEqual(c.get("/api/settings/inference", headers=AUTH).json(), baseline)
                self.assertFalse(self.record.exists())

    def test_manual_model_and_character_history_survive_app_restart(self):
        prompts = []
        sent_bodies = []
        discovery_available = True

        def handler(req):
            self.assertEqual(req.url.host, "127.0.0.1")
            self.assertNotIn("Authorization", req.headers)
            if req.url.path == "/v1/models":
                if discovery_available:
                    return httpx.Response(200, json={"data": [{"id": "discovered"}]})
                return httpx.Response(404)
            self.assertEqual(req.url.path, "/v1/chat/completions")
            payload = json.loads(req.content)
            self.assertEqual(payload["model"], "manual-model")
            sent_bodies.append(payload)
            prompts.append(payload["messages"])
            return httpx.Response(200, json={"model": "manual-model", "choices": [
                {"message": {"role": "assistant", "content": f"response {len(prompts)}"}}]})

        self.provider(handler)
        first_body = {"character_id": "companion", "messages": [{"role": "user", "content": "first turn"}]}
        with TestClient(create_app(self.config)) as c:
            r = c.put("/api/settings/inference", headers=AUTH, json={"base_url": LOCAL, "model": "manual-model"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(c.get("/api/inference/models", headers=AUTH).json(), {"models": [{"id": "discovered"}]})
            discovery_available = False
            self.assertEqual(c.get("/api/inference/models", headers=AUTH).status_code, 502)
            self.assertEqual(c.post("/api/settings/inference/test", headers=AUTH).json(), {"checked": "chat"})
            first_body['generation'] = {'top_p':0.87, 'frequency_penalty':0.2, 'presence_penalty':0, 'seed':17, 'stop':['END']}
            reviewed = c.post('/api/chat/inspect', headers=AUTH, json=first_body).raise_for_status().json()
            first = c.post("/api/chat", headers=AUTH, json={**first_body,'inspected':reviewed['payload_revision']})
            self.assertEqual(reviewed['payload'], sent_bodies[-1])
            self.assertEqual(first.status_code, 200, first.text)
            tid = first.json()["thread_id"]

        with TestClient(create_app(self.config)) as c:
            self.assertEqual(c.get("/api/settings/inference", headers=AUTH).json()["model"], "manual-model")
            second = c.post("/api/chat", headers=AUTH, json={**first_body, "thread_id": tid,
                            "messages": [{"role": "user", "content": "second turn"}]})
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(second.json()["thread_id"], tid)
            history = c.get(f"/api/threads/{tid}", headers=AUTH).json()
            self.assertEqual(history["meta"]["message_count"], 4)
            expected = ["first turn", "response 2", "second turn", "response 3"]
            self.assertEqual([m["content"] for m in history["messages"]], expected)
            self.assertEqual([m["content"] for m in prompts[-1][-3:]], expected[:3])


if __name__ == "__main__":
    unittest.main(verbosity=2)
