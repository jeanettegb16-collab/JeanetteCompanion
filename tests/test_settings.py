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


def test_typed_backups_and_ambiguous_legacy_restore():
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        c, d, _ = make_env(tmp)
        card = Path(d["cards"]) / "aria.yaml"
        persona = Path(d["personas"]) / card.name
        persona.write_text("name: Original persona\n", encoding="utf-8")
        old_card, old_persona = card.read_bytes(), persona.read_bytes()
        card_backup = c.put("/api/characters/aria", headers=H,
                            json={"name": "New card"}).json()["backup"]
        persona_backup = c.put("/api/personas/aria", headers=H,
                               json={"name": "New persona"}).json()["backup"]
        assert card_backup != persona_backup
        backups = Path(d["backups"])
        legacy = backups / "aria_20000101T000000Z.yaml"
        legacy.write_bytes(old_card)
        changed_card, changed_persona = card.read_bytes(), persona.read_bytes()

        def restore(name):
            return c.post("/api/settings/restore", headers=H, json={"backup": name})

        r = restore(legacy.name)
        assert r.status_code == 400 and "ambiguous" in r.json()["detail"]
        assert card.read_bytes() == changed_card and persona.read_bytes() == changed_persona
        assert len(list(backups.iterdir())) == 3
        r = restore(persona_backup)
        assert r.status_code == 200 and persona.read_bytes() == old_persona
        assert card.read_bytes() == changed_card
        assert restore(r.json()["previous_backup"]).status_code == 200
        assert persona.read_bytes() == changed_persona
        assert restore(card_backup).status_code == 200 and card.read_bytes() == old_card
        assert legacy.read_bytes() == old_card

        unique = backups / "jeanette_20000101T000000Z.yaml"
        unique.write_text("name: Legacy persona\n", encoding="utf-8")
        assert restore(unique.name).status_code == 200
        assert P.load_persona("jeanette", d["personas"]).name == "Legacy persona"


def test_rejected_restores_do_not_change_targets_or_create_backups():
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        c, d, _ = make_env(tmp)
        card = Path(d["cards"]) / "aria.yaml"
        persona = Path(d["personas"]) / "jeanette.yaml"
        prompt = Path(d["sp"])
        unrelated = prompt.with_name("system.yaml")
        unrelated.write_bytes(b"untouched: true")
        original = {p: p.read_bytes() for p in (card, persona, prompt, unrelated)}
        backups = Path(d["backups"])
        for filename, data in (
            ("aria_20000101T000000Z.yaml", b"name: missing instruction"),
            ("aria_20000101T000000Z-2.yaml", b"invalid: ["),
            ("aria_20000101T000000Z-3.yaml", b"instruction: " + b"x" * (16 * 1024)),
            ("jeanette_20000101T000000Z.yaml", b"description: [invalid]"),
            ("system_prompt_20000101T000000Z.md", b" " * (32 * 1024 + 1)),
            ("system_prompt_20000101T000000Z-2.md", b"  "),
            ("system.yaml_20000101T000000Z", b"overwrite: true"),
            ("system_20000101T000000Z.yaml", b"overwrite: true"),
        ):
            (backups / filename).write_bytes(data)
        outside = Path(tmp) / "system_prompt_20000101T000000Z-3.md"
        outside.write_bytes(b"do not restore")
        try:
            (backups / outside.name).symlink_to(outside)
        except OSError:
            pass  # Windows may not permit symlinks for this account
        names_before = set(backups.iterdir())
        unsafe = ("../" + outside.name, "..\\" + outside.name, str(outside),
                  "C:" + outside.name, outside.name + ":stream")
        for name in (*[p.name for p in names_before], *unsafe):
            r = c.post("/api/settings/restore", headers=H, json={"backup": name})
            assert r.status_code == 400, name
        assert set(backups.iterdir()) == names_before
        assert all(p.read_bytes() == contents for p, contents in original.items())
        assert outside.read_bytes() == b"do not restore"
        listing = c.get("/api/settings/backups", headers=H).json()["backups"]
        assert outside.name not in {item["name"] for item in listing}


def test_settings_reject_escaping_targets():
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        c, d, _ = make_env(tmp)
        prompt = Path(d["sp"])
        outside = prompt.parent / "outside"
        outside.mkdir()
        outside_card = outside / "external.yaml"
        outside_card.write_text("instruction: Synthetic outside card\n", encoding="utf-8")
        card_link = Path(d["cards"]) / "external.yaml"
        try:
            card_link.symlink_to(outside_card)
        except OSError:
            return  # Windows may not permit symlinks for this account
        assert c.put("/api/characters/external", headers=H,
                     json={"name": "Should not write"}).status_code == 404
        assert outside_card.read_text(encoding="utf-8") == "instruction: Synthetic outside card\n"
        assert card_link.is_symlink()
        assert not list(Path(d["backups"]).iterdir())


def test_concurrent_edits_preserve_both_fields_and_the_backup_chain():
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from threading import Barrier
    from unittest.mock import patch
    from companion.core import settings as S
    import yaml

    with tempfile.TemporaryDirectory() as tmp:
        c, d, _ = make_env(tmp)
        path = Path(d["cards"]) / "aria.yaml"
        before = path.read_bytes()
        barrier = Barrier(2)

        def update(body):
            barrier.wait(timeout=5)
            return c.put("/api/characters/aria", headers=H, json=body)

        with patch.object(S.time, "strftime", return_value="20000101T000000Z"):
            with ThreadPoolExecutor(2) as pool:
                replies = list(pool.map(update, ({"name": "Revised name"},
                                                 {"instruction": "Revised instruction"})))
        assert all(r.status_code == 200 for r in replies)
        changed = C.load_card("aria", d["cards"])
        assert (changed.name, changed.instruction) == ("Revised name", "Revised instruction")
        names = [r.json()["backup"] for r in replies]
        assert len(set(names)) == 2
        history = [p.read_bytes() for p in (Path(d["backups"]) / n for n in names)]
        assert before in history
        intermediate = yaml.safe_load(next(data for data in history if data != before))
        assert (intermediate["name"] == changed.name) != (intermediate["instruction"] == changed.instruction)


if __name__ == "__main__":
    print("M1-C batch 1 settings tests")
    print("----------------------------------------")
    check("auth required on settings routes", test_auth_required)
    check("system prompt get/put roundtrip + backup", test_system_prompt_roundtrip)
    check("invalid system prompt leaves file intact", test_system_prompt_invalid_leaves_file_intact)
    check("backups never overwritten", test_backups_never_overwritten)
    check("restore works and is itself reversible", test_restore_is_reversible)
    check("typed restores disambiguate targets and preserve legacy backups", test_typed_backups_and_ambiguous_legacy_restore)
    check("unsafe restore targets and invalid backups change no files", test_rejected_restores_do_not_change_targets_or_create_backups)
    check("settings edits cannot write through escaping targets", test_settings_reject_escaping_targets)
    check("concurrent settings edits preserve fields and backup chain", test_concurrent_edits_preserve_both_fields_and_the_backup_chain)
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
