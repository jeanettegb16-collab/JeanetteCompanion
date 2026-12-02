# Development Status

## Current State

**M0-B: Complete** (2026-12-02). M0-A was completed 2026-12-01.

Server starts on 127.0.0.1:8600 with a port-conflict check. The inference client talks to any OpenAI-compatible /v1 endpoint; the API key is read from a file (API_KEY_FILE in .env) with optional best-effort discovery in STUDIO_AUTH_DIR. A real chat round-trip through Qwen3.8-27B has been verified via POST /api/chat. Minimal web UI served at /.

## What Works

- Directory structure is complete
- Config loading verified (`load_config()` runs clean)
- Server startup, /health, token gate, and port-conflict error all tested
- Auth handling tested: bad key -> clean 401/502, key content never appears in logs or responses
- Real inference round-trip tested end-to-end (200 OK, ~2.3s)
- Web chat UI served at /

## What's Next

1. Context-limit verification: 8K -> 16K -> 32K -> 64K (record latency/success), then update system.yaml with the verified limit
2. First commit / publish repository
3. M1: character card + basic conversation loop

## Known Issues

- The 401 -> re-discover retry path in inference.py is implemented but not exercised in tests
- Context limits in system.yaml are conservative defaults, not yet verified against the model

## Decisions Log

| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-12-01 | user_profile.yaml starts empty | Design consent model before storing personal data |
| 2026-12-01 | API key via file path in .env, not value | Never commit/log the key itself |
| 2026-12-01 | M0 split into A and B | Recoverable checkpoint before network integration |
| 2026-12-01 | Minimal deps in M0 | Fewer things to break; voice/browser deps come later |
| 2026-12-02 | Best-effort key discovery (optional) | Studio renames its key file on restart; explicit API_KEY_FILE stays primary |
