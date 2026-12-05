r"""
Deterministic tests for M1-B routers (characters, personas, threads; chat in batch 3).

No network, no model calls: a FakeClient stands in for InferenceClient.
Run with: venv\Scripts\python.exe tests\test_routers.py
"""

import json
import os
import shutil
import sys
import tempfile
import threading
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from companion.routers.chat import create_chat_router
from companion.routers.characters import create_characters_router
from companion.routers.personas import create_personas_router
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


class HangingClient(FakeClient):
    """Same reply, but blocks inside chat until the test lets it finish."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def chat(self, messages, model=None, max_tokens=512, temperature=0.7):
        result = super().chat(messages, model, max_tokens, temperature)
        self.entered.set()
        self.release.wait(10)
        return result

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


def make_dirs(tmp):
    cards = os.path.join(tmp, "cards")
    personas = os.path.join(tmp, "personas")
    threads = os.path.join(tmp, "threads")
    os.makedirs(cards)
    os.makedirs(personas)
    with open(os.path.join(cards, "aria.yaml"), "w", encoding="utf-8") as f:
        f.write("name: Aria\ninstruction: You are Aria.\nreminder: Stay in character.\n")
    with open(os.path.join(cards, "broken.yaml"), "w", encoding="utf-8") as f:
        f.write("- a\n- list\n")  # invalid card -> discovery error
    with open(os.path.join(personas, "jeanette.yaml"), "w", encoding="utf-8") as f:
        f.write("name: Jeanette\ndescription: The owner.\n")
    return cards, personas, threads


def make_app(tmp):
    cards, personas, threads = make_dirs(tmp)
    fake = FakeClient()
    app = FastAPI()
    app.include_router(create_chat_router(CONFIG, fake, cards_dir=cards,
                                          personas_dir=personas, threads_dir=threads))
    app.include_router(create_characters_router(CONFIG, cards_dir=cards))
    app.include_router(create_personas_router(CONFIG, personas_dir=personas))
    app.include_router(create_threads_router(CONFIG, threads_dir=threads))
    return TestClient(app), threads, fake


def test_auth_required():
    tmp = tempfile.mkdtemp()
    try:
        c, _, _ = make_app(tmp)
        assert c.get("/api/characters").status_code == 401
        assert c.get("/api/personas").status_code == 401
        assert c.get("/api/threads").status_code == 401
        r = c.get("/api/characters", headers={"X-Auth-Token": "wrong"})
        assert r.status_code == 401
    finally:
        shutil.rmtree(tmp)


def test_auth_fails_closed_without_configured_token():
    from companion.server import create_app

    protected = [("GET", "/api/characters", None), ("GET", "/api/personas", None),
                 ("GET", "/api/threads", None), ("GET", "/api/inference/models", None),
                 ("GET", "/api/settings/backups", None),
                 ("POST", "/api/chat", {"messages": []}),
                 ("PUT", "/api/settings/system-prompt", {"content": "synthetic"})]
    for token_config in ({}, {"ui_auth_token": None}, {"ui_auth_token": ""},
                         {"ui_auth_token": "  \t"}):
        config = {"env": {"host": "127.0.0.1", "port": 8600, **token_config},
                  "inference": {"mode": "explicit"}}
        fake = FakeClient()
        with TestClient(create_app(config, client=fake)) as client:
            for headers in ({}, {"X-Auth-Token": "wrong"}):
                for method, path, body in protected:
                    assert client.request(method, path, json=body, headers=headers).status_code == 401
            assert client.get("/").status_code == 200
            assert client.get("/health").status_code == 200
        assert fake.calls == []


def test_characters_list_and_detail():
    tmp = tempfile.mkdtemp()
    try:
        c, _, _ = make_app(tmp)
        r = c.get("/api/characters", headers=H)
        assert r.status_code == 200
        body = r.json()
        assert [x["id"] for x in body["cards"]] == ["aria"], body
        aria = body["cards"][0]
        assert aria["name"] == "Aria" and aria["has_reminder"] is True
        assert aria["has_avatar"] is False  # unset -> False, not an error
        assert len(body["errors"]) == 1 and "broken.yaml" in body["errors"][0]

        d = c.get("/api/characters/aria", headers=H).json()
        assert d["instruction"] == "You are Aria." and d["reminder"] == "Stay in character."
        assert c.get("/api/characters/nope", headers=H).status_code == 404
    finally:
        shutil.rmtree(tmp)


def test_character_media():
    tmp = tempfile.mkdtemp()
    try:
        c, _, _ = make_app(tmp)
        # unset media -> 404
        assert c.get("/api/characters/aria/media", headers=H).status_code == 404
        # bad kind -> 400
        assert c.get("/api/characters/aria/media?kind=wallpaper", headers=H).status_code == 400
        # real file served
        cards = os.path.join(tmp, "cards")
        av = os.path.join(cards, "avatars")
        os.makedirs(av)
        png = b"\x89PNG\r\n\x1a\n fake"
        with open(os.path.join(av, "a.png"), "wb") as f:
            f.write(png)
        with open(os.path.join(cards, "aria.yaml"), "a", encoding="utf-8") as f:
            f.write("avatar: avatars/a.png\n")
        r = c.get("/api/characters/aria/media", headers=H)
        assert r.status_code == 200 and r.content == png
    finally:
        shutil.rmtree(tmp)


def test_personas_list_and_detail():
    tmp = tempfile.mkdtemp()
    try:
        c, _, _ = make_app(tmp)
        body = c.get("/api/personas", headers=H).json()
        assert [p["id"] for p in body["personas"]] == ["jeanette"]
        d = c.get("/api/personas/jeanette", headers=H).json()
        assert d == {"id": "jeanette", "name": "Jeanette", "description": "The owner."}
        assert c.get("/api/personas/nope", headers=H).status_code == 404
    finally:
        shutil.rmtree(tmp)


def test_threads_endpoints():
    from companion.core import characters as C, personas as P, threads as T
    tmp = tempfile.mkdtemp()
    try:
        c, tdir, _ = make_app(tmp)
        cards, personas = os.path.join(tmp, "cards"), os.path.join(tmp, "personas")
        card = C.load_card("aria", cards)
        persona = P.load_persona("jeanette", personas)
        t = T.create_thread(card, persona, model="fake-model", threads_dir=tdir)
        tid = t.meta["thread_id"]

        listing = c.get("/api/threads", headers=H).json()["threads"]
        assert len(listing) == 1 and listing[0]["ok"] is True
        assert "character_snapshot" not in listing[0]

        full = c.get(f"/api/threads/{tid}", headers=H).json()
        assert full["meta"]["message_count"] == 0 and full["messages"] == []

        r = c.post(f"/api/threads/{tid}/messages", headers=H,
                   json={"role": "user", "content": "hello"})
        assert r.status_code == 200
        assert r.json()["meta"]["message_count"] == 1

        # bad role -> 400, missing thread -> 404
        assert c.post(f"/api/threads/{tid}/messages", headers=H,
                      json={"role": "system", "content": "x"}).status_code == 400
        assert c.get("/api/threads/nope", headers=H).status_code == 404

        # corrupt file -> 500, and a failed read must not alter the corrupt bytes
        path = os.path.join(tdir, tid + ".jsonl")
        corrupt_bytes = b"not json\n"
        with open(path, "wb") as f:
            f.write(corrupt_bytes)
        r = c.get(f"/api/threads/{tid}", headers=H)
        assert r.status_code == 500
        assert open(path, "rb").read() == corrupt_bytes, "corrupt file must be untouched"
    finally:
        shutil.rmtree(tmp)


def test_chat_raw_mode_passthrough():
    tmp = tempfile.mkdtemp()
    try:
        c, _, fake = make_app(tmp)
        raw_msgs = [{"role": "user", "content": "hello raw"}]
        r = c.post("/api/chat", headers=H, json={"messages": raw_msgs, "max_tokens": 77})
        assert r.status_code == 200
        # response is the inference result, untouched (old UI contract)
        assert r.json()["choices"][0]["message"]["content"] == "ECHO"
        assert "thread_id" not in r.json()
        # client received exactly what the client sent
        call = fake.calls[-1]
        assert call["messages"] == raw_msgs and call["max_tokens"] == 77
    finally:
        shutil.rmtree(tmp)


def test_chat_character_mode_new_thread_and_continuation():
    from companion.core import threads as T
    tmp = tempfile.mkdtemp()
    try:
        c, tdir, fake = make_app(tmp)

        r = c.post("/api/chat", headers=H, json={
            "character_id": "aria", "persona_id": "jeanette",
            "messages": [{"role": "user", "content": "hi aria"}]})
        assert r.status_code == 200, r.text
        body = r.json()
        tid = body["thread_id"]
        assert body["response"]["choices"][0]["message"]["content"] == "ECHO"

        # thread persisted: user turn + assistant reply, full snapshots
        t = T.get_thread(tid, tdir)
        assert [m["content"] for m in t.messages] == ["hi aria", "ECHO"]
        assert t.meta["character_snapshot"]["instruction"] == "You are Aria."
        assert t.meta["persona_snapshot"]["description"] == "The owner."
        assert t.meta["message_count"] == 2

        # the assembled prompt sent to inference: one leading system message,
        # initial messages of the card would appear (aria has none), then the turn
        sent = fake.calls[-1]["messages"]
        assert [m["role"] for m in sent] == ["system", "user"], sent
        sysmsg = sent[0]["content"]
        assert "You are Aria." in sysmsg and "Jeanette" in sysmsg
        assert "Stay in character." in sysmsg, "reminder must be inside the system block"

        # continuation: same thread -> history included, no new thread created
        r2 = c.post("/api/chat", headers=H, json={
            "character_id": "aria", "thread_id": tid,
            "messages": [{"role": "user", "content": "again"}]})
        assert r2.status_code == 200 and r2.json()["thread_id"] == tid
        sent2 = fake.calls[-1]["messages"]
        assert [m["role"] for m in sent2] == ["system", "user", "assistant", "user"], sent2
        t2 = T.get_thread(tid, tdir)
        assert t2.meta["message_count"] == 4

        rejected = c.post('/api/chat', headers=H, json={'character_id': 'aria', 'persona_id': 'default',
                          'thread_id': tid, 'messages': [{'role': 'user', 'content': 'wrong persona'}]})
        assert rejected.status_code == 409
        assert T.get_thread(tid, tdir).meta['message_count'] == 4
        assert 'Jeanette' in sent2[0]['content'], 'omitted persona must retain the saved binding'

        # listing shows the thread
        listing = c.get("/api/threads", headers=H).json()["threads"]
        assert [e["thread_id"] for e in listing] == [tid]
    finally:
        shutil.rmtree(tmp)


def test_chat_character_mode_errors():
    tmp = tempfile.mkdtemp()
    try:
        c, _, fake = make_app(tmp)
        # unknown card / persona -> 404
        assert c.post("/api/chat", headers=H, json={
            "character_id": "nope", "messages": [{"role": "user", "content": "x"}]}).status_code == 404
        assert c.post("/api/chat", headers=H, json={
            "character_id": "aria", "persona_id": "nope",
            "messages": [{"role": "user", "content": "x"}]}).status_code == 404
        # bad new turns -> 400 (and no thread created)
        for bad in ([{"role": "system", "content": "x"}], [{"role": "user", "content": "  "}], []):
            assert c.post("/api/chat", headers=H, json={
                "character_id": "aria", "messages": bad}).status_code == 400
        assert c.get("/api/threads", headers=H).json()["threads"] == []
        # unknown thread id -> 404
        assert c.post("/api/chat", headers=H, json={
            "character_id": "aria", "thread_id": "nope",
            "messages": [{"role": "user", "content": "x"}]}).status_code == 404
    finally:
        shutil.rmtree(tmp)


def test_chat_turn_holds_thread_and_refuses_overlaps():
    """Batch 2: a generation owns its thread; overlaps get 409, reads stay up."""
    from companion.core import characters as C, personas as P, threads as T
    tmp = tempfile.mkdtemp()
    try:
        cards, personas, threads_dir = make_dirs(tmp)
        client = HangingClient()
        app = FastAPI()
        app.include_router(create_chat_router(CONFIG, client, cards_dir=cards,
                                              personas_dir=personas, threads_dir=threads_dir))
        app.include_router(create_threads_router(CONFIG, threads_dir=threads_dir))
        card = C.load_card("aria", cards)
        persona = P.load_persona("jeanette", personas)
        tid = T.create_thread(card, persona, threads_dir=threads_dir).meta["thread_id"]

        outcome = {}

        def run():
            with TestClient(app) as c:
                outcome["r"] = c.post("/api/chat", headers=H, json={
                    "character_id": "aria", "thread_id": tid,
                    "messages": [{"role": "user", "content": "lento"}]})

        th = threading.Thread(target=run)
        th.start()
        assert client.entered.wait(10), "generation never started"
        with TestClient(app) as c:
            # reads remain available while the generation is pending
            assert c.get(f"/api/threads/{tid}", headers=H).status_code == 200
            assert c.get("/api/threads", headers=H).status_code == 200
            # a manual append on the busy thread is refused, without mutation
            r = c.post(f"/api/threads/{tid}/messages", headers=H,
                       json={"role": "user", "content": "intruso"})
            assert r.status_code == 409, r.text
            # a second turn on the same thread is refused too
            r2 = c.post("/api/chat", headers=H, json={
                "character_id": "aria", "thread_id": tid,
                "messages": [{"role": "user", "content": "superpuesto"}]})
            assert r2.status_code == 409, r2.text
            # neither refusal wrote anything: the pending turn's user message
            # (persisted before inference) is the only thing on disk so far
            full = c.get(f"/api/threads/{tid}", headers=H).json()
            assert full["meta"]["message_count"] == 1, full["meta"]
            assert [m["content"] for m in full["messages"]] == ["lento"], full["messages"]
        client.release.set()
        th.join(15)
        assert not th.is_alive()
        assert outcome["r"].status_code == 200, outcome["r"].text

        contents = [m["content"] for m in T.get_thread(tid, threads_dir).messages]
        assert contents == ["lento", "ECHO"], contents
    finally:
        shutil.rmtree(tmp)


def test_chat_duplicate_new_thread_id_concurrent():
    """Batch 2: two turns racing on the SAME generated id -> one wins, one 409s.

    No thread_id is sent (that path answers 404 for an unknown id and never
    reaches inference): the race is on the id the router allocates itself,
    so new_thread_id is pinned to one fixed value for both requests.
    """
    from companion.core import threads as T
    tmp = tempfile.mkdtemp()
    cards, personas, threads_dir = make_dirs(tmp)
    client = HangingClient()
    th = None
    outcome = {}
    try:
        app = FastAPI()
        app.include_router(create_chat_router(CONFIG, client, cards_dir=cards,
                                              personas_dir=personas, threads_dir=threads_dir))

        def run():
            with TestClient(app) as c:
                outcome["r"] = c.post("/api/chat", headers=H, json={
                    "character_id": "aria",
                    "messages": [{"role": "user", "content": "primero"}]})

        with mock.patch.object(T, "new_thread_id", return_value="raced-thread"):
            th = threading.Thread(target=run)
            th.start()
            assert client.entered.wait(10), "the first generation never started"
            with TestClient(app) as c:
                r = c.post("/api/chat", headers=H, json={
                    "character_id": "aria",
                    "messages": [{"role": "user", "content": "segundo"}]})
                assert r.status_code == 409, r.text
            client.release.set()
            th.join(15)
        assert not th.is_alive()
        assert outcome["r"].status_code == 200, outcome["r"].text
        assert os.path.isfile(os.path.join(threads_dir, "raced-thread.jsonl"))
    finally:
        client.release.set()  # nunca deja la generación colgada
        if th is not None:
            th.join(15)
        shutil.rmtree(tmp)


def test_chat_assistant_write_failure_returns_500():
    """Batch 2: a failed assistant save is a 500 and the user turn survives."""
    from companion.core import threads as T
    tmp = tempfile.mkdtemp()
    try:
        c, tdir, fake = make_app(tmp)
        real_write = T._write_atomic

        def fail_on_assistant(path, lines):
            if lines and lines[-1].get("role") == "assistant":
                raise T.ThreadWriteError("no space left on device")
            return real_write(path, lines)

        with mock.patch.object(T, "_write_atomic", side_effect=fail_on_assistant):
            r = c.post("/api/chat", headers=H, json={
                "character_id": "aria", "persona_id": "jeanette",
                "messages": [{"role": "user", "content": "guardame esto"}]})
        assert r.status_code == 500, r.text

        # the user turn was persisted BEFORE inference: it must still be there
        listing = c.get("/api/threads", headers=H).json()["threads"]
        assert len(listing) == 1, listing
        assert listing[0]["ok"] is True and listing[0]["message_count"] == 1, listing[0]
        t = T.get_thread(listing[0]["thread_id"], tdir)
        assert [m["content"] for m in t.messages] == ["guardame esto"], t.messages
    finally:
        shutil.rmtree(tmp)


def test_create_app_full_stack():
    """create_app with a fake client: health, raw chat, static old UI."""
    from companion.server import create_app
    full_config = {
        "env": {"ui_auth_token": TOKEN, "host": "127.0.0.1", "port": 8600},
        "inference": {"mode": "explicit", "explicit": {"host": "127.0.0.1", "port": 53996}},
        "context": {"conversation_history_budget": 24576},
    }
    fake = FakeClient()
    app = create_app(full_config, client=fake)
    with TestClient(app) as c:
        h = c.get("/health").json()
        assert h == {"status": "ok", "server": "127.0.0.1:8600", "version": app.version}

        # raw /api/chat through the real factory (old UI contract)
        r = c.post("/api/chat", headers=H, json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "ECHO"

        # new routers reachable through the factory (real config dirs)
        cards = c.get("/api/characters", headers=H).json()
        assert any(x["id"] == "companion" for x in cards["cards"]), cards
        personas = c.get("/api/personas", headers=H).json()
        assert any(x["id"] == "default" for x in personas["personas"])

        # old UI still served at /
        r = c.get("/")
        assert r.status_code == 200 and "<html" in r.text.lower()

        # models endpoint auth preserved
        assert c.get("/api/inference/models").status_code == 401
        assert c.get("/api/inference/models", headers=H).json()["models"] == [{"id": "fake-model"}]
    assert len(fake.calls) == 1, "only the raw chat call should hit the client"


def main():
    print("M1-B router tests (batch 1+2)")
    print("-" * 40)
    check("auth required on all /api routes", test_auth_required)
    check("missing and blank auth deny protected reads and writes", test_auth_fails_closed_without_configured_token)
    check("characters list + detail + errors", test_characters_list_and_detail)
    check("character media serving", test_character_media)
    check("personas list + detail", test_personas_list_and_detail)
    check("threads list/get/append + error mapping", test_threads_endpoints)
    check("chat raw mode passthrough (old UI contract)", test_chat_raw_mode_passthrough)
    check("chat character mode: create, continue, snapshots", test_chat_character_mode_new_thread_and_continuation)
    check("chat character mode error mapping", test_chat_character_mode_errors)
    check("chat turn holds thread: 409 overlaps, reads OK", test_chat_turn_holds_thread_and_refuses_overlaps)
    check("chat duplicate new thread id raced -> 409", test_chat_duplicate_new_thread_id_concurrent)
    check("chat assistant write failure -> 500, user turn kept", test_chat_assistant_write_failure_returns_500)
    check("create_app full stack (health/raw chat/UI/models)", test_create_app_full_stack)
    print("-" * 40)
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {FAILURES}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
