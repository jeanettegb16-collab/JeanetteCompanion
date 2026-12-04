r"""
Deterministic tests for M1-A core modules (characters, personas, prompt, threads).

No test framework, no network, no model calls. Run with:
    venv\Scripts\python.exe tests\test_core.py
Exits non-zero if any check fails.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from companion.core import characters as C
from companion.core import personas as P
from companion.core import prompt as PR
from companion.core import threads as T

FAILURES = []


def check(name, fn):
    try:
        fn()
        print(f"  PASS  {name}")
    except AssertionError as e:
        FAILURES.append(name)
        print(f"  FAIL  {name}: {e}")
    except Exception as e:  # unexpected error = failure
        FAILURES.append(name)
        print(f"  ERROR {name}: {e.__class__.__name__}: {e}")


def make_card_dir(tmp):
    d = os.path.join(tmp, "cards")
    os.makedirs(d)
    def w(name, text):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(text)
    w("good.yaml", """
name: Aria
tagline: the librarian
temperature: 0.85
instruction: You are Aria, a librarian.
reminder: Never break the fourth wall.
initial_messages:
  - author: ai
    content: The bell above the door chimes.
  - author: user
    content: "*looks up from the desk*"
avatar: null
background: null
""")
    w("noname.yaml", "instruction: You are a stub.\n")
    w("badauthor.yaml", "name: X\ninstruction: hi\ninitial_messages:\n  - author: dragon\n    content: hi\n")
    w("badtemp.yaml", "name: X\ninstruction: hi\ntemperature: 7\n")
    w("notamap.yaml", "- just\n- a\n- list\n")
    return d


def make_persona_dir(tmp):
    d = os.path.join(tmp, "personas")
    os.makedirs(d)
    with open(os.path.join(d, "jeanette.yaml"), "w", encoding="utf-8") as f:
        f.write("name: Jeanette\ndescription: The owner of this machine.\n")
    with open(os.path.join(d, "bare.yaml"), "w", encoding="utf-8") as f:
        f.write("# nothing but a comment\n")
    with open(os.path.join(d, "badname.yaml"), "w", encoding="utf-8") as f:
        f.write("name: 42\n")
    return d


def test_card_discovery():
    tmp = tempfile.mkdtemp()
    try:
        d = make_card_dir(tmp)
        cards, errors = C.discover_cards(d)
        assert [c.id for c in cards] == ["good", "noname"], f"got {[c.id for c in cards]}"
        assert len(errors) == 3, f"expected 3 errors, got {errors}"
        assert any("badauthor.yaml" in e for e in errors)
        assert any("badtemp.yaml" in e for e in errors)
        assert any("notamap.yaml" in e for e in errors)
    finally:
        shutil.rmtree(tmp)


def test_card_load_and_fallback():
    tmp = tempfile.mkdtemp()
    try:
        d = make_card_dir(tmp)
        card = C.load_card("good", d)
        assert card.name == "Aria"
        assert card.temperature == 0.85
        assert card.reminder == "Never break the fourth wall."
        assert len(card.initial_messages) == 2
        assert card.raw["tagline"] == "the librarian"
        stub = C.load_card("noname", d)
        assert stub.name == "noname", "name should fall back to card id"
        try:
            C.load_card("missing", d)
            raise SystemExit("expected CardError")
        except C.CardError:
            pass
    finally:
        shutil.rmtree(tmp)


def test_persona_discovery():
    tmp = tempfile.mkdtemp()
    try:
        d = make_persona_dir(tmp)
        personas, errors = P.discover_personas(d)
        assert [p.id for p in personas] == ["bare", "jeanette"], f"got {[p.id for p in personas]}"
        assert len(errors) == 1 and "badname.yaml" in errors[0], f"errors={errors}"
        bare = P.load_persona("bare", d)
        assert bare.name == "bare" and bare.description == ""
    finally:
        shutil.rmtree(tmp)


def _fixture():
    tmp = tempfile.mkdtemp()
    card = C.CharacterCard(
        id="aria", name="Aria", instruction="You are Aria.",
        reminder="Stay in character.",
        initial_messages=[{"author": "ai", "content": "*the door creaks open*"}],
        raw={"name": "Aria", "instruction": "You are Aria."},
    )
    persona = P.Persona(id="jeanette", name="Jeanette", description="The owner.",
                        raw={"name": "Jeanette"})
    return tmp, card, persona


def test_assembly_order():
    _, card, persona = _fixture()
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    msgs = PR.assemble_messages("BASE", card, persona, history, include_initial=False)
    roles = [m["role"] for m in msgs]
    # one leading system message only (the configured model's template
    # rejects trailing system messages - verified by round-trip)
    assert roles == ["system", "user", "assistant"], roles
    sysmsg = msgs[0]["content"]
    # logical order preserved inside it; reminder is the final layer
    assert sysmsg.index("BASE") < sysmsg.index("You are Aria.") < \
           sysmsg.index("Jeanette") < sysmsg.index("Stay in character."), \
        f"layer order wrong: {sysmsg!r}"


def test_assembly_initial_and_memory():
    _, card, persona = _fixture()
    msgs = PR.assemble_messages("BASE", card, persona, [], include_initial=True,
                                memory_block="MEMORY SLOT TEXT")
    assert msgs[0]["role"] == "system" and "MEMORY SLOT TEXT" in msgs[0]["content"], \
        "memory block belongs in the consolidated system message"
    # memory before reminder inside the system message...
    assert msgs[0]["content"].index("MEMORY SLOT TEXT") < \
           msgs[0]["content"].index("Stay in character.")
    # ...initial messages are separate turns AFTER the system message
    assert [m["role"] for m in msgs] == ["system", "assistant"]
    assert msgs[1]["content"] == "*the door creaks open*"


def test_assembly_history_validation():
    _, card, persona = _fixture()
    try:
        PR.assemble_messages("B", card, persona, [{"role": "dragon", "content": "x"}])
        raise SystemExit("expected PromptError")
    except PR.PromptError:
        pass


def test_fit_to_budget():
    msgs = [{"role": "system", "content": "s" * 40}]
    for i in range(20):
        msgs.append({"role": "user", "content": "x" * 400})  # ~104 tokens each
    out = PR.fit_to_budget(msgs, 350)
    assert out[0]["role"] == "system", "system messages are never dropped"
    assert out[-1] is msgs[-1], "final message must survive"
    assert PR._approx_tokens(out) <= 350, f"still over budget: {PR._approx_tokens(out)}"
    assert len(out) < len(msgs), "something must have been dropped"


def test_system_prompt_loader():
    text = PR.load_system_prompt()
    assert isinstance(text, str) and len(text.strip()) > 50, "default system prompt missing/empty"


def test_thread_lifecycle_and_metadata():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        t = T.create_thread(card, persona, model="test-model-1b", threads_dir=tdir)
        tid = t.meta["thread_id"]
        for key in ("created_at", "updated_at", "character_id", "persona_id", "model", "message_count"):
            assert key in t.meta, f"meta missing {key}"
        assert t.meta["character_id"] == "aria" and t.meta["persona_id"] == "jeanette"
        assert t.meta["model"] == "test-model-1b"

        t = T.append_message(tid, "user", "hello there", threads_dir=tdir)
        t = T.append_message(tid, "assistant", "hi Jeanette", model="test-model-2b", threads_dir=tdir)
        assert t.meta["message_count"] == 2
        assert t.meta["model"] == "test-model-2b", "model should track latest generation"

        loaded = T.get_thread(tid, threads_dir=tdir)
        assert [m["content"] for m in loaded.messages] == ["hello there", "hi Jeanette"]
        listing = T.list_threads(tdir)
        assert len(listing) == 1 and listing[0]["ok"] is True
        assert listing[0]["message_count"] == 2
        assert "character_snapshot" not in listing[0], "list must exclude snapshots"
    finally:
        shutil.rmtree(tmp)


def test_thread_snapshot_independence():
    tmp = tempfile.mkdtemp()
    try:
        cdir = os.path.join(tmp, "cards")
        os.makedirs(cdir)
        path = os.path.join(cdir, "aria.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write("name: Aria\ninstruction: VERSION ONE\n")
        card = C.load_card("aria", cdir)
        pdir = os.path.join(tmp, "personas")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "jeanette.yaml"), "w", encoding="utf-8") as f:
            f.write("name: Jeanette\ndescription: FIRST DESCRIPTION\n")
        persona = P.load_persona("jeanette", pdir)

        tdir = os.path.join(tmp, "threads")
        t = T.create_thread(card, persona, threads_dir=tdir)
        T.append_message(t.meta["thread_id"], "user", "hi", threads_dir=tdir)

        # edit the source configs after the thread exists
        with open(path, "w", encoding="utf-8") as f:
            f.write("name: Aria\ninstruction: VERSION TWO\n")
        with open(os.path.join(pdir, "jeanette.yaml"), "w", encoding="utf-8") as f:
            f.write("name: Jeanette\ndescription: SECOND DESCRIPTION\n")

        loaded = T.get_thread(t.meta["thread_id"], threads_dir=tdir)
        assert loaded.meta["character_snapshot"]["instruction"] == "VERSION ONE"
        assert loaded.meta["persona_snapshot"]["description"] == "FIRST DESCRIPTION"

        # delete the source configs entirely - thread must still be reproducible
        shutil.rmtree(cdir)
        shutil.rmtree(pdir)
        loaded = T.get_thread(t.meta["thread_id"], threads_dir=tdir)
        assert loaded.meta["character_snapshot"]["instruction"] == "VERSION ONE"
    finally:
        shutil.rmtree(tmp)


def test_corrupt_thread_never_touched():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        os.makedirs(tdir)
        bad = os.path.join(tdir, "corrupt.jsonl")
        original = b"this is not json at all\n"
        with open(bad, "wb") as f:
            f.write(original)

        try:
            T.get_thread("corrupt", threads_dir=tdir)
            raise SystemExit("expected CorruptThreadError")
        except T.CorruptThreadError:
            pass
        try:
            T.append_message("corrupt", "user", "x", threads_dir=tdir)
            raise SystemExit("expected error on append to corrupt thread")
        except T.CorruptThreadError:
            pass
        with open(bad, "rb") as f:
            assert f.read() == original, "corrupt file must remain byte-identical"

        listing = T.list_threads(tdir)
        entry = [e for e in listing if e["thread_id"] == "corrupt"][0]
        assert entry["ok"] is False and entry.get("error"), f"bad listing entry: {entry}"

        # count mismatch also counts as corrupt
        t = T.create_thread(card, persona, threads_dir=tdir)
        tid = t.meta["thread_id"]
        path = os.path.join(tdir, tid + ".jsonl")
        lines = open(path, encoding="utf-8").read().splitlines()
        meta = json.loads(lines[0])
        meta["message_count"] = 5  # lies
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join([json.dumps(meta)] + lines[1:]) + "\n")
        try:
            T.get_thread(tid, threads_dir=tdir)
            raise SystemExit("expected CorruptThreadError for count mismatch")
        except T.CorruptThreadError:
            pass
    finally:
        shutil.rmtree(tmp)


def test_media_path_containment():
    tmp = tempfile.mkdtemp()
    try:
        d = os.path.join(tmp, "cards")
        os.makedirs(os.path.join(d, "avatars"))
        outside = os.path.join(tmp, "secret.png")
        with open(outside, "wb") as f:
            f.write(b"x")
        good = os.path.join(d, "avatars", "a.png")
        with open(good, "wb") as f:
            f.write(b"x")

        def card_with(avatar):
            return C.CharacterCard(id="x", name="X", instruction="hi",
                                   avatar=avatar, directory=d)

        # normal relative path inside the directory works
        assert card_with("avatars/a.png").media_path("avatar") == good
        # traversal escapes -> rejected
        assert card_with("../secret.png").media_path("avatar") is None
        # absolute path -> rejected
        abs_ = outside if os.name != "nt" else "C:\\temp\\x.png"
        assert card_with(abs_).media_path("avatar") is None
        # symlink to a file OUTSIDE the directory -> rejected
        link_out = os.path.join(d, "link_out.png")
        os.symlink(outside, link_out)
        assert card_with("link_out.png").media_path("avatar") is None
        # symlink to a file INSIDE the directory -> allowed (resolves inside)
        link_in = os.path.join(d, "link_in.png")
        os.symlink(good, link_in)
        assert card_with("link_in.png").media_path("avatar") == good
        # missing file -> None as before
        assert card_with("avatars/nope.png").media_path("avatar") is None
    finally:
        shutil.rmtree(tmp)


def test_create_thread_collision_rejected():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        t1 = T.create_thread(card, persona, threads_dir=tdir, thread_id="fixed-id-1")
        path = os.path.join(tdir, "fixed-id-1.jsonl")
        before = open(path, "rb").read()
        try:
            T.create_thread(card, persona, threads_dir=tdir, thread_id="fixed-id-1")
            raise SystemExit("expected ThreadError on duplicate id")
        except T.ThreadError:
            pass
        assert open(path, "rb").read() == before, "existing thread must be untouched"
        # generated ids still work and never collide with the fixed one
        t2 = T.create_thread(card, persona, threads_dir=tdir)
        assert t2.meta["thread_id"] != "fixed-id-1"
    finally:
        shutil.rmtree(tmp)


def test_invalid_thread_ids():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        for bad in ("../evil", "a/b", "x y", ""):
            try:
                T.get_thread(bad, threads_dir=tdir)
                raise SystemExit(f"expected ThreadError for {bad!r}")
            except T.ThreadError:
                pass
    finally:
        shutil.rmtree(tmp)


def test_missing_thread():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        try:
            T.get_thread("nope", threads_dir=tdir)
            raise SystemExit("expected ThreadError for missing thread")
        except T.ThreadError as e:
            assert "not found" in str(e)
    finally:
        shutil.rmtree(tmp)


def test_invalid_message_rejected_before_write():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        t = T.create_thread(card, persona, threads_dir=tdir)
        tid = t.meta["thread_id"]
        path = os.path.join(tdir, tid + ".jsonl")
        before = open(path, "rb").read()
        for role, content in (("system", "x"), ("user", "   "), ("user", None), ("assistant", "")):
            try:
                T.append_message(tid, role, content, threads_dir=tdir)
                raise SystemExit(f"expected ThreadError for {role!r}/{content!r}")
            except T.ThreadError:
                pass
        assert open(path, "rb").read() == before, "file must be untouched after rejections"
    finally:
        shutil.rmtree(tmp)


def test_orphan_temp_files_ignored():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        T.create_thread(card, persona, threads_dir=tdir)
        with open(os.path.join(tdir, "stray.jsonl.tmp"), "w", encoding="utf-8") as f:
            f.write("{}")
        with open(os.path.join(tdir, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("hi")
        listing = T.list_threads(tdir)
        assert len(listing) == 1 and listing[0]["ok"] is True
    finally:
        shutil.rmtree(tmp)


def test_budget_system_only_overrun():
    # system messages alone exceed the budget: nothing droppable, no crash
    msgs = [{"role": "system", "content": "s" * 40} for _ in range(3)]
    out = PR.fit_to_budget(msgs, 10)
    assert len(out) == 3 and all(m["role"] == "system" for m in out), \
        "undroppable system-only list must be returned intact"


def test_empty_system_and_absent_optionals():
    _, card, persona = _fixture()
    bare_card = C.CharacterCard(id="b", name="B", instruction="You are B.")  # no reminder/initial
    msgs = PR.assemble_messages("", bare_card, persona, [], memory_block=None)
    assert [m["role"] for m in msgs] == ["system"], f"got {[m['role'] for m in msgs]}"
    content = msgs[0]["content"]
    assert "You are B." in content and "Jeanette" in content
    # whitespace-only system prompt is skipped too (card instruction leads)
    msgs2 = PR.assemble_messages("   ", bare_card, persona, [{"role": "user", "content": "hi"}])
    assert [m["role"] for m in msgs2] == ["system", "user"]
    assert msgs2[0]["content"].startswith("You are B."), \
        f"whitespace system prompt must be skipped: {msgs2[0]['content'][:40]!r}"


def test_config_and_thread_path_containment():
    from pathlib import Path
    from unittest.mock import patch
    from companion.core import characters as C, personas as P, prompt as PR, threads as T

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        inside = base / "inside"
        inside.mkdir()
        outside = base / "outside.yaml"
        outside.write_text("instruction: synthetic\nname: Synthetic\n", encoding="utf-8")
        (inside / "caf\u00e9 local.yaml").write_bytes(outside.read_bytes())
        for load, error in ((C.load_card, C.CardError), (P.load_persona, P.PersonaError)):
            assert load("caf\u00e9 local", str(inside)).name == "Synthetic"
            for name in ("../outside", r"..\outside", str(outside.with_suffix("")),
                         "C:outside", "NUL", "file:stream", "name.", "name "):
                try:
                    load(name, str(inside))
                except error:
                    pass
                else:
                    raise AssertionError("invalid ID was accepted")
        card = C.load_card("caf\u00e9 local", str(inside))
        persona = P.load_persona("caf\u00e9 local", str(inside))
        T.create_thread(card, persona, threads_dir=str(base), thread_id="external")
        for name in ("../external", "NUL", "external.", "C:external"):
            try:
                T._thread_path(str(inside), name)
            except T.ThreadError:
                pass
            else:
                raise AssertionError("invalid thread ID was accepted")

        try:
            (inside / "linked.yaml").symlink_to(outside)
            (inside / "linked.jsonl").symlink_to(base / "external.jsonl")
            (inside / "local.jsonl.tmp").symlink_to(outside)
        except OSError:  # Windows may not permit symlinks for this account
            return
        for load, discover, error in ((C.load_card, C.discover_cards, C.CardError),
                                      (P.load_persona, P.discover_personas, P.PersonaError)):
            assert [item.id for item in discover(str(inside))[0]] == ["caf\u00e9 local"]
            try:
                load("linked", str(inside))
            except error:
                pass
            else:
                raise AssertionError("escaping config link was read")
        with patch.object(PR, "DEFAULT_SYSTEM_PROMPT_PATH", str(inside / "linked.yaml")):
            try:
                PR.load_system_prompt()
            except FileNotFoundError:
                pass
            else:
                raise AssertionError("escaping prompt link was read")
        # a thread file that is a link escaping the directory is still refused
        try:
            T.get_thread("linked", str(inside))
        except T.ThreadError:
            pass
        else:
            raise AssertionError("escaping thread path was used")

        # the legacy FIXED temp name is no longer used: a pre-existing
        # <thread>.jsonl.tmp symlink is ignored and left byte-for-byte alone,
        # and the create it used to block now succeeds
        legacy_tmp = inside / "local.jsonl.tmp"
        assert legacy_tmp.is_symlink()
        before = outside.read_bytes()
        T.create_thread(card, persona, threads_dir=str(inside), thread_id="local")
        assert legacy_tmp.is_symlink(), "legacy temp link must be left untouched"
        assert legacy_tmp.resolve() == outside.resolve()
        assert outside.read_bytes() == before
        assert os.path.isfile(inside / "local.jsonl")


def test_concurrent_appends_are_serialized():
    """Batch 2: the read-modify-write is atomic; no append is ever lost.

    Workers may interleave between themselves: only each worker's OWN
    order has to survive, not any block of contiguous positions.
    """
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        t = T.create_thread(card, persona, threads_dir=tdir)
        tid = t.meta["thread_id"]

        errors = []

        def worker(n):
            try:
                for i in range(5):
                    T.append_message(tid, "user", f"w{n}-{i}", threads_dir=tdir)
            except Exception as exc:  # reported by the main thread
                errors.append(exc)

        workers = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(30)

        assert not errors, errors
        loaded = T.get_thread(tid, threads_dir=tdir)
        contents = [m["content"] for m in loaded.messages]
        assert loaded.meta["message_count"] == 30, loaded.meta["message_count"]
        assert len(set(contents)) == 30, "appends were lost or duplicated"
        for n in range(6):
            mine = [c for c in contents if c.startswith(f"w{n}-")]
            positions = [contents.index(c) for c in mine]
            assert positions == sorted(positions), f"worker {n} order lost: {positions}"
    finally:
        shutil.rmtree(tmp)


def test_concurrent_duplicate_create_is_rejected():
    """Batch 2: the create check+write is atomic, only one thread wins."""
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        won, lost = [], []

        def worker():
            try:
                won.append(T.create_thread(card, persona, threads_dir=tdir,
                                           thread_id="same-id"))
            except T.ThreadError as e:
                lost.append(e)

        workers = [threading.Thread(target=worker) for _ in range(6)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(30)

        assert len(won) == 1 and len(lost) == 5, f"won={len(won)} lost={len(lost)}"
        assert all("already exists" in str(e) for e in lost), lost
        assert len(os.listdir(tdir)) == 1
    finally:
        shutil.rmtree(tmp)


def test_alias_roots_share_one_gate_and_never_lose_appends():
    """Batch 2: every spelling of the same thread dir must share ONE gate.

    A gate held through one spelling is held for all of them, and appends
    issued through mixed spellings land in the same file, per-caller in
    order and without loss.
    """
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        tid = T.create_thread(card, persona, threads_dir=tdir).meta["thread_id"]
        aliases = [tdir, os.path.join(tmp, ".", "threads"), tdir + os.sep,
                   os.path.realpath(tdir)]
        if os.name == "nt":
            aliases.append(tdir.upper())

        # 1) a gate held via one spelling refuses the others
        entered, release, errors = threading.Event(), threading.Event(), []

        def hold():
            try:
                with T.thread_mutating(tid, os.path.realpath(tdir)):
                    entered.set()
                    release.wait(10)
            except Exception as e:  # reported by the main thread
                errors.append(e)

        th = threading.Thread(target=hold)
        th.start()
        assert entered.wait(10), "the holder thread never reached the gate"
        try:
            with T.thread_mutating(tid, tdir, blocking=False):
                raise AssertionError("an alias spelling bypassed the mutation gate")
        except T.ThreadBusyError:
            pass
        release.set()
        th.join(15)
        assert not errors, errors
        assert not th.is_alive()

        # 2) appends through mixed spellings: same file, no loss, own order
        def append_all(n):
            for i in range(4):
                T.append_message(tid, "user", f"a{n}-{i}",
                                 threads_dir=aliases[n % len(aliases)])

        workers = [threading.Thread(target=append_all, args=(n,)) for n in range(4)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(30)

        loaded = T.get_thread(tid, tdir)
        assert loaded.meta["message_count"] == 16, loaded.meta["message_count"]
        contents = [m["content"] for m in loaded.messages]
        assert len(set(contents)) == 16, "appends were lost or duplicated"
        for n in range(4):
            mine = [c for c in contents if c.startswith(f"a{n}-")]
            positions = [contents.index(c) for c in mine]
            assert positions == sorted(positions), f"worker {n} order lost: {positions}"
    finally:
        shutil.rmtree(tmp)


def test_legacy_crlf_and_unicode_separators():
    """Batch 2: only a real newline separates records; CRLF and old meta survive."""
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        os.makedirs(tdir)
        meta = {"type": "meta", "version": T.META_VERSION, "thread_id": "legacy",
                "created_at": "2020-01-01T00:00:00+00:00",
                "updated_at": "2020-01-01T00:00:00+00:00",
                "character_id": "aria", "persona_id": "jeanette", "model": None,
                "message_count": 2, "character_snapshot": {}, "persona_snapshot": {}}
        records = [meta,
                   {"type": "msg", "role": "user",
                    "content": "primera\u2028segunda", "ts": "2020-01-01T00:00:00+00:00"},
                   {"type": "msg", "role": "assistant",
                    "content": "tercera", "ts": "2020-01-01T00:00:01+00:00"}]
        with open(os.path.join(tdir, "legacy.jsonl"), "w", encoding="utf-8",
                  newline="\r\n") as f:
            f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in records))

        loaded = T.get_thread("legacy", tdir)
        assert [m["content"] for m in loaded.messages] == ["primera\u2028segunda", "tercera"], \
            [m["content"] for m in loaded.messages]
        assert loaded.meta["character_id"] == "aria" and loaded.meta["message_count"] == 2

        t = T.append_message("legacy", "user", "cuarta", threads_dir=tdir)
        assert t.meta["message_count"] == 3
        assert [m["content"] for m in t.messages][-1] == "cuarta"
    finally:
        shutil.rmtree(tmp)


def test_malformed_jsonl_is_reported_without_salvaging_it():
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        tid = "damaged"
        T.create_thread(card, persona, threads_dir=tdir, thread_id=tid)
        thread = T.append_message(tid, "user", "saved", threads_dir=tdir)
        path = os.path.join(tdir, tid + ".jsonl")
        with open(path, "rb") as f:
            before = f.read()
        meta, msg = before.splitlines()
        invalid_files = {
            "truncated record": before[:-4],
            "invalid UTF-8": before.replace(b"saved", b"\xff"),
            "blank record": meta + b"\n\n" + msg + b"\n",
            "bare CR separator": meta + b"\r" + msg + b"\n",
            "boolean count": json.dumps(dict(thread.meta, message_count=True)).encode() + b"\n" + msg,
            "float version": json.dumps(dict(thread.meta, version=1.0)).encode() + b"\n" + msg,
            "duplicate key": meta + b"\n" + msg[:-1] + b', "content": "duplicate"}\n',
            "non-finite number": meta + b"\n" + msg[:-1] + b', "extra": NaN}\n',
            "overflowed number": meta + b"\n" + msg[:-1] + b', "extra": 1e999}\n',
            "lone surrogate": before.replace(b"saved", b"\\ud800"),
        }
        for label, damaged in invalid_files.items():
            with open(path, "wb") as f:
                f.write(damaged)
            for operation in (lambda: T.get_thread(tid, tdir),
                              lambda: T.append_message(tid, "user", "retry", threads_dir=tdir)):
                try:
                    operation()
                except T.CorruptThreadError:
                    pass
                else:
                    raise AssertionError(f"accepted {label}")
            entry, = T.list_threads(tdir)
            assert entry["ok"] is False and entry["thread_id"] == tid, label
            with open(path, "rb") as f:
                assert f.read() == damaged, label
            assert os.listdir(tdir) == [tid + ".jsonl"], label
    finally:
        shutil.rmtree(tmp)


def test_interrupted_lock_acquisition_releases_registry_claim():
    with tempfile.TemporaryDirectory() as tdir:
        tid = "interrupted"
        key = T._lock_key(T._thread_path(tdir, tid))
        lock = mock.Mock()
        lock.acquire.side_effect = KeyboardInterrupt
        with T._LOCKS_GUARD:
            T._LOCKS[key] = {"refs": 0, "lock": lock}
        try:
            with T.thread_mutating(tid, tdir):
                raise AssertionError("interrupted acquisition entered the gate")
        except KeyboardInterrupt:
            pass
        lock.release.assert_not_called()
        assert key not in T._LOCKS
        with T.thread_mutating(tid, tdir, blocking=False):
            assert T._LOCKS[key]["refs"] == 1
        assert key not in T._LOCKS


def test_write_failure_keeps_prior_bytes_and_cleans_own_temp():
    """Batch 2: fsync/replace failure -> typed error, old file intact, no temp left."""
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        t = T.create_thread(card, persona, threads_dir=tdir)
        tid = t.meta["thread_id"]
        path = os.path.join(tdir, tid + ".jsonl")
        before = open(path, "rb").read()
        stray = os.path.join(tdir, "orphan.jsonl.tmp")
        with open(stray, "wb") as f:
            f.write(b"orphan left by an earlier crash\n")

        for target, failure, expected in (
            ("fsync", OSError(28, "no space left on device"), T.ThreadWriteError),
            ("replace", OSError(1, "operation failed"), T.ThreadWriteError),
            ("fsync", KeyboardInterrupt(), KeyboardInterrupt),
        ):
            with mock.patch.object(T.os, target, side_effect=failure):
                try:
                    T.append_message(tid, "user", "no se guardo", threads_dir=tdir)
                except expected:
                    pass
                else:
                    raise AssertionError(f"{target} failure must raise {expected.__name__}")
            assert open(path, "rb").read() == before, f"prior bytes changed after {target} failure"
            temps = [n for n in os.listdir(tdir) if n.endswith(".tmp")]
            assert temps == ["orphan.jsonl.tmp"], f"temp not cleaned after {target}: {temps}"
            with open(stray, "rb") as f:
                assert f.read().startswith(b"orphan"), "an orphan temp must never be touched"
        assert T.get_thread(tid, threads_dir=tdir).meta["message_count"] == 0
        try:
            T.append_message(tid, "user", "\ud800", threads_dir=tdir)
        except T.ThreadWriteError:
            pass
        else:
            raise AssertionError("unencodable content must raise ThreadWriteError")
        with open(path, "rb") as f:
            assert f.read() == before
        with T.thread_mutating(tid, tdir, blocking=False):
            T.append_message(tid, "user", "retry", threads_dir=tdir)
        assert [m["content"] for m in T.get_thread(tid, tdir).messages] == ["retry"]
    finally:
        shutil.rmtree(tmp)


def test_abandoned_temp_never_promoted():
    """Batch 2: a successful write leaves no residue and ignores foreign temps."""
    tmp, card, persona = _fixture()
    try:
        tdir = os.path.join(tmp, "threads")
        t = T.create_thread(card, persona, threads_dir=tdir)
        tid = t.meta["thread_id"]
        stray = os.path.join(tdir, tid + ".jsonl.abandoned.tmp")
        candidate = [dict(t.meta, message_count=1),
                     {"type": "msg", "role": "user", "content": "uncommitted", "ts": t.meta["created_at"]}]
        payload = ("\n".join(json.dumps(record) for record in candidate) + "\n").encode("utf-8")
        with open(stray, "wb") as f:
            f.write(payload)
        assert T.get_thread(tid, tdir).messages == []
        T.append_message(tid, "user", "hola", threads_dir=tdir)
        assert [m["content"] for m in T.get_thread(tid, tdir).messages] == ["hola"]
        with open(stray, "rb") as f:
            assert f.read() == payload, "abandoned temp was modified"
        listing = T.list_threads(tdir)
        assert [e["thread_id"] for e in listing] == [tid] and listing[0]["ok"] is True
    finally:
        shutil.rmtree(tmp)


def main():
    print("M1-A core tests")
    print("-" * 40)
    check("card discovery (valid + 3 invalid reported)", test_card_discovery)
    check("card load, name fallback, missing card", test_card_load_and_fallback)
    check("persona discovery and validation", test_persona_discovery)
    check("prompt assembly order (reminder last)", test_assembly_order)
    check("initial messages + memory slot placement", test_assembly_initial_and_memory)
    check("history validation raises PromptError", test_assembly_history_validation)
    check("fit_to_budget drops oldest, keeps system+last", test_fit_to_budget)
    check("system prompt loader finds config file", test_system_prompt_loader)
    check("thread lifecycle + required metadata", test_thread_lifecycle_and_metadata)
    check("snapshots survive source edits and deletion", test_thread_snapshot_independence)
    check("corrupt threads raise and stay untouched", test_corrupt_thread_never_touched)
    check("config and thread paths stay under their roots", test_config_and_thread_path_containment)
    check("media path containment (traversal/abs/symlink)", test_media_path_containment)
    check("create_thread rejects duplicate id", test_create_thread_collision_rejected)
    check("invalid thread ids rejected", test_invalid_thread_ids)
    check("missing thread raises", test_missing_thread)
    check("invalid messages rejected before write", test_invalid_message_rejected_before_write)
    check("orphan temp files ignored by listing", test_orphan_temp_files_ignored)
    check("budget overrun with system-only messages", test_budget_system_only_overrun)
    check("empty system prompt, absent optionals", test_empty_system_and_absent_optionals)
    check("concurrent appends are serialized (no lost writes)", test_concurrent_appends_are_serialized)
    check("concurrent duplicate create rejected", test_concurrent_duplicate_create_is_rejected)
    check("alias roots share one gate, appends never lost", test_alias_roots_share_one_gate_and_never_lose_appends)
    check("legacy CRLF + unicode separators parsed", test_legacy_crlf_and_unicode_separators)
    check("malformed JSONL reported without changing bytes", test_malformed_jsonl_is_reported_without_salvaging_it)
    check("interrupted lock acquisition releases registry claim", test_interrupted_lock_acquisition_releases_registry_claim)
    check("write failure keeps prior bytes, cleans own temp, permits retry", test_write_failure_keeps_prior_bytes_and_cleans_own_temp)
    check("abandoned temp never promoted", test_abandoned_temp_never_promoted)
    print("-" * 40)
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {FAILURES}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
