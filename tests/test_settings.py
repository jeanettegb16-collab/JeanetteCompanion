r"""
Deterministic tests for M1-C batch 1: settings router + core.settings.

No network, no model calls: a FakeClient stands in for InferenceClient.
Covers: system prompt get/put, validation failures leaving files intact,
backup creation (never overwritten), restore (reversible), partial
character/persona edits, exact prompt preview, Optional temperature
override semantics, and model metadata recording.

Run with: venv\Scripts\python.exe tests\test_settings.py
"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from companion.core import characters as C
from companion.core import personas as P
from companion.core import prompt as PR
from companion.routers.chat import create_chat_router
from companion.routers.settings import create_settings_router
from companion.routers.threads import create_threads_router


class FakeClient:
    """Stands in for InferenceClient: records calls, returns a fixed reply."""
    base_url = "http://fake/v1"
    key_source = "fake"

    def __init__(self):
        self.key_available = True
        self.calls = []

    def load_key(self):
        return True

    def models(self):
        return [{"id": "fake-model"}]

    def chat(self, messages, model=None, max_tokens=512, temperature=0.7):
        self.calls.append({"messages": messages, "model": model,
                           "max_tokens": max_tokens, "temperature": temperature})
        return {"object": "chat.completion", "model": model or "fake-model",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ECHO"},
                             "finish_reason": "stop"}]}


TOKEN = "test-token"
CONFIG = {"env": {"ui_auth_token": TOKEN, "host": "127.0.0.1", "port": 8600}}
H = {"X-Auth-Token": TOKEN}

FAILURES = []


def check(name, fn):
    try:
        fn()
        print(f"  PASS  {name}")
    except AssertionError as e:
        FAILURES.append(name)
        print(f"  FAIL  {name}: {e}")
    except Exception as e:
        FAILURES.append(name)
        print(f"  ERROR {name}: {e.__class__.__name__}: {e}")


def make_env(tmp):
    cards = os.path.join(tmp, "cards")
    personas = os.path.join(tmp, "personas")
    threads = os.path.join(tmp, "threads")
    backups = os.path.join(tmp, "backups")
    sp = os.path.join(tmp, "system_prompt.md")
    for d in (cards, personas, threads, backups):
        os.makedirs(d)
    with open(os.path.join(cards, "aria.yaml"), "w", encoding="utf-8") as f:
        f.write("name: Aria\ninstruction: You are Aria.\n"
                "reminder: Stay in character.\ntemperature: 0.9\n"
                "initial_messages:\n  - author: ai\n    content: Aria appears.\n")
    with open(os.path.join(personas, "jeanette.yaml"), "w", encoding="utf-8") as f:
        f.write("name: Jeanette\ndescription: The owner.\n")
    with open(sp, "w", encoding="utf-8") as f:
        f.write("# Base\nBe kind.\n")
    fake = FakeClient()
    app = FastAPI()
    app.include_router(create_chat_router(CONFIG, fake, cards_dir=cards,
                                          personas_dir=personas, threads_dir=threads))
    app.include_router(create_settings_router(CONFIG, cards_dir=cards,
                                              personas_dir=personas, backups_dir=backups,
                                              system_prompt_path=sp))
    app.include_router(create_threads_router(CONFIG, threads_dir=threads))
    return TestClient(app), {"cards": cards, "personas": personas,
                             "threads": threads, "backups": backups, "sp": sp}, fake


def test_auth_required():
    tmp = tempfile.mkdtemp()
    try:
        c, _, _ = make_env(tmp)
        assert c.get("/api/settings/system-prompt").status_code == 401
        r = c.put("/api/settings/system-prompt", json={"content": "x"},
                  headers={"X-Auth-Token": "wrong"})
        assert r.status_code == 401
        assert c.get("/api/settings/backups").status_code == 401
    finally:
        shutil.rmtree(tmp)


def test_system_prompt_roundtrip():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        assert c.get("/api/settings/system-prompt", headers=H).json()["content"] == "# Base\nBe kind.\n"
        r = c.put("/api/settings/system-prompt", json={"content": "v2 prompt"}, headers=H)
        assert r.status_code == 200 and r.json()["ok"], r.text
        assert open(d["sp"], encoding="utf-8").read() == "v2 prompt"
        # a backup of the ORIGINAL content exists
        backups = c.get("/api/settings/backups", headers=H).json()["backups"]
        assert len(backups) == 1, backups
        bname = backups[0]["name"]
        assert open(os.path.join(d["backups"], bname), encoding="utf-8").read() == "# Base\nBe kind.\n"
    finally:
        shutil.rmtree(tmp)


def test_system_prompt_invalid_leaves_file_intact():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        original = open(d["sp"], encoding="utf-8").read()
        assert c.put("/api/settings/system-prompt", json={"content": "   "}, headers=H).status_code == 400
        huge = {"content": "x" * (32 * 1024 + 1)}
        assert c.put("/api/settings/system-prompt", json=huge, headers=H).status_code == 400
        assert open(d["sp"], encoding="utf-8").read() == original
    finally:
        shutil.rmtree(tmp)


def test_backups_never_overwritten():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        for v in ("v1", "v2", "v3"):  # same second -> name collision path
            r = c.put("/api/settings/system-prompt", json={"content": v}, headers=H)
            assert r.status_code == 200, r.text
        names = [b["name"] for b in c.get("/api/settings/backups", headers=H).json()["backups"]]
        assert len(names) == 3 and len(set(names)) == 3, names
    finally:
        shutil.rmtree(tmp)


def test_restore_is_reversible():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        c.put("/api/settings/system-prompt", json={"content": "version-A"}, headers=H)
        backup_a = c.get("/api/settings/backups", headers=H).json()["backups"][0]["name"]
        c.put("/api/settings/system-prompt", json={"content": "version-B"}, headers=H)
        assert open(d["sp"], encoding="utf-8").read() == "version-B"

        r = c.post("/api/settings/restore", json={"backup": backup_a}, headers=H)
        assert r.status_code == 200, r.text
        # backup_a holds the content that preceded version-A (the seed prompt)
        assert open(d["sp"], encoding="utf-8").read() == "# Base\nBe kind.\n"
        # the current (version-B) file was backed up before being replaced
        assert r.json()["previous_backup"]
        prev = r.json()["previous_backup"]
        assert open(os.path.join(d["backups"], prev), encoding="utf-8").read() == "version-B"

        # unknown backup -> 404, file untouched
        r = c.post("/api/settings/restore", json={"backup": "nope_19700101T000000Z.md"}, headers=H)
        assert r.status_code == 404
        assert open(d["sp"], encoding="utf-8").read() == "# Base\nBe kind.\n"
    finally:
        shutil.rmtree(tmp)


def test_character_partial_edit_preserves_other_fields():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        r = c.put("/api/characters/aria", json={"instruction": "You are Aria v2."}, headers=H)
        assert r.status_code == 200, r.text
        import yaml
        data = yaml.safe_load(open(os.path.join(d["cards"], "aria.yaml"), encoding="utf-8"))
        assert data["instruction"] == "You are Aria v2."
        assert data["name"] == "Aria" and data["reminder"] == "Stay in character."
        assert data["temperature"] == 0.9
        assert data["initial_messages"][0]["content"] == "Aria appears."
    finally:
        shutil.rmtree(tmp)


def test_character_invalid_edit_rejected_intact():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        original = open(os.path.join(d["cards"], "aria.yaml"), encoding="utf-8").read()
        r = c.put("/api/characters/aria", json={"instruction": "   "}, headers=H)
        assert r.status_code == 400, r.text
        assert open(os.path.join(d["cards"], "aria.yaml"), encoding="utf-8").read() == original
        # unknown card -> 404
        assert c.put("/api/characters/ghost", json={"instruction": "x"}, headers=H).status_code == 404
    finally:
        shutil.rmtree(tmp)


def test_persona_edit():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        r = c.put("/api/personas/jeanette", json={"description": "The owner v2."}, headers=H)
        assert r.status_code == 200, r.text
        import yaml
        data = yaml.safe_load(open(os.path.join(d["personas"], "jeanette.yaml"), encoding="utf-8"))
        assert data["name"] == "Jeanette" and data["description"] == "The owner v2."
        assert c.put("/api/personas/ghost", json={"name": "G"}, headers=H).status_code == 404
    finally:
        shutil.rmtree(tmp)


def test_prompt_preview_matches_core_exactly():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        r = c.post("/api/prompt/preview",
                   json={"character_id": "aria", "persona_id": "jeanette"}, headers=H)
        assert r.status_code == 200, r.text
        body = r.json()

        # independent expectation straight from core (what chat actually sends)
        sp = open(d["sp"], encoding="utf-8").read()
        card = C.load_card("aria", d["cards"])
        persona = P.load_persona("jeanette", d["personas"])
        expected_layers = PR.build_system_layers(sp, card, persona)
        expected_assembled = PR.assemble_messages(sp, card, persona, [], include_initial=True)
        assert body["layers"] == expected_layers
        assert body["assembled"] == expected_assembled

        # structural invariants: single leading system message, reminder last layer,
        # initial messages included for a new thread
        assert body["assembled"][0]["role"] == "system"
        assert all(l in body["assembled"][0]["content"] for l in expected_layers)
        assert expected_layers[-1].startswith("Stay in character.") or \
               "Stay in character." in expected_layers[-1]
        assert any(m.get("content") == "Aria appears." for m in body["assembled"])
    finally:
        shutil.rmtree(tmp)


def test_temperature_omitted_uses_card_default():
    tmp = tempfile.mkdtemp()
    try:
        c, d, fake = make_env(tmp)
        r = c.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}],
                                      "character_id": "aria"}, headers=H)
        assert r.status_code == 200, r.text
        assert fake.calls[-1]["temperature"] == 0.9  # card default applied
    finally:
        shutil.rmtree(tmp)


def test_temperature_explicit_overrides_card():
    tmp = tempfile.mkdtemp()
    try:
        c, d, fake = make_env(tmp)
        r = c.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}],
                                      "character_id": "aria", "temperature": 0.3}, headers=H)
        assert r.status_code == 200, r.text
        assert fake.calls[-1]["temperature"] == 0.3
    finally:
        shutil.rmtree(tmp)


def test_raw_mode_temperature_omitted_defaults_07():
    tmp = tempfile.mkdtemp()
    try:
        c, d, fake = make_env(tmp)
        r = c.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=H)
        assert r.status_code == 200, r.text
        assert fake.calls[-1]["temperature"] == 0.7  # old contract preserved
    finally:
        shutil.rmtree(tmp)


def test_model_metadata_recorded():
    tmp = tempfile.mkdtemp()
    try:
        c, d, _ = make_env(tmp)
        r = c.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}],
                                      "character_id": "aria"}, headers=H)
        thread_id = r.json()["thread_id"]
        meta = c.get(f"/api/threads/{thread_id}", headers=H).json()["meta"]
        assert meta["model"] == "fake-model", meta  # actual model name recorded
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    print("M1-C batch 1 settings tests")
    print("----------------------------------------")
    check("auth required on settings routes", test_auth_required)
    check("system prompt get/put roundtrip + backup", test_system_prompt_roundtrip)
    check("invalid system prompt leaves file intact", test_system_prompt_invalid_leaves_file_intact)
    check("backups never overwritten", test_backups_never_overwritten)
    check("restore works and is itself reversible", test_restore_is_reversible)
    check("partial character edit preserves other fields", test_character_partial_edit_preserves_other_fields)
    check("invalid character edit rejected, file intact", test_character_invalid_edit_rejected_intact)
    check("persona edit + unknown persona 404", test_persona_edit)
    check("prompt preview matches core assembly exactly", test_prompt_preview_matches_core_exactly)
    check("temperature omitted -> card default", test_temperature_omitted_uses_card_default)
    check("temperature explicit -> overrides card", test_temperature_explicit_overrides_card)
    check("raw mode temperature omitted -> 0.7", test_raw_mode_temperature_omitted_defaults_07)
    check("actual model recorded in thread meta", test_model_metadata_recorded)
    print("----------------------------------------")
    if FAILURES:
        print(f"FAILURES ({len(FAILURES)}): {FAILURES}")
        sys.exit(1)
    print("ALL PASS")
