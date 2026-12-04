# Development Status

## Current State

**M1: Complete** (2026-12-04). M0-A (2026-12-01), M0-B (2026-12-02), M1-A (core modules), M1-B (routers + character-mode chat), M1-C batch 1 (safe settings editing). Server reports v0.2.0-m1b.

Server starts on 127.0.0.1:8600 with a port-conflict check. The inference client talks to any OpenAI-compatible /v1 endpoint; the API key is read from a file (API_KEY_FILE in .env) with optional best-effort discovery in STUDIO_AUTH_DIR. Web UI served at /.

## What Works

- Config loading, server startup, /health, token gate, port-conflict check (M0, tested)
- Auth handling: bad key -> clean 401/502; key content never appears in logs or responses (M0, tested)
- Real inference round-trip end-to-end (M0-B, verified against Qwen3.8-27B via llama.cpp)
- Character cards: YAML discovery/loading/validation, path-containment-safe media (M1-A, tested)
- Personas: YAML discovery/loading/validation, independent of cards (M1-A, tested)
- Prompt assembly: layered system prompt merged into one leading system message (template-verified against the configured model), approximate token budgeting (M1-A, tested)
- Threads: JSONL per thread, atomic writes, full card/persona snapshots, corruption detection without data loss (M1-A, tested)
- Character-mode chat: thread auto-creation, user turns persisted BEFORE inference (crash safety), assistant reply persisted after (M1-B, tested)
- Raw-mode chat: byte-identical to M0-B contract (tested)
- Safe settings editing: atomic writes, timestamped never-overwritten backups, reversible restores, preview endpoint reproducing exact assembly (M1-C batch 1, tested)
- REST API: /api/characters, /api/personas, /api/threads, /api/settings, /api/prompt/preview - all token-gated (M1-B/C, tested)

Test suite: tests/test_core.py, tests/test_settings.py, tests/test_routers.py - ALL PASS (2026-12-04). Run each directly: `venv\Scripts\python.exe tests\test_<name>.py`.

## What's Next

1. Context-limit verification: 8K -> 16K -> 32K -> 64K (record latency/success), then update system.yaml with the verified limit (carried over from M0-B)
2. M2: persistent memory (see ARCHITECTURE data flow; memory_block slot already exists in prompt assembly)
3. UI: current index.html is minimal (raw mode only); character/thread browsing UI is M6 territory but a usable interim UI would help daily use

## Known Issues

- Token counting in fit_to_budget is APPROXIMATE (~4 chars/token). Spanish and other non-English text tokenizes denser; budget enforcement can overflow. Real tokenizer planned.
- system_prompt_budget and memory_retrieval_budget in system.yaml are declared but not yet enforced at assembly time (only conversation_history_budget is applied).
- The 401 -> re-discover retry path in inference.py is implemented but not exercised in tests.
- Context limits in system.yaml are conservative defaults, not yet verified against the model.
- Threads snapshot the card/persona at creation for reproducibility, but chat assembly uses the CURRENT card/persona configs on each request (snapshot is archival, not active).

## Decisions Log

| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-12-01 | user_profile.yaml starts empty | Design consent model before storing personal data |
| 2026-12-01 | API key via file path in .env, not value | Never commit/log the key itself |
| 2026-12-01 | M0 split into A and B | Recoverable checkpoint before network integration |
| 2026-12-01 | Minimal deps in M0 | Fewer things to break; voice/browser deps come later |
| 2026-12-02 | Best-effort key discovery (optional) | Studio renames its key file on restart; explicit API_KEY_FILE stays primary |
| 2026-12-03 | Single leading system message, all layers joined | Configured model's chat template rejects trailing/multiple system messages |
| 2026-12-03 | Threads as JSONL, atomic whole-file rewrites | No database dependency; a thread file is never partially written |
| 2026-12-04 | User turns persisted before inference | A crashed generation never loses the user's words |
| 2026-12-04 | data/threads/ gitignored | Conversation content is personal data; never committed |
