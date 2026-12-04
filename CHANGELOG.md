# Changelog

## M1 (2026-12-03/04)

- companion/core/characters.py: YAML character cards - discovery, validation, path-containment-safe avatar/background (M1-A)
- companion/core/personas.py: user personas, independent of cards (M1-A)
- companion/core/prompt.py: layered prompt assembly into one leading system message (template-verified), approximate token budgeting (M1-A)
- companion/core/threads.py: JSONL thread storage - atomic writes, card/persona snapshots, corruption detection without overwrite (M1-A)
- companion/core/settings.py: safe config editing - atomic writes, timestamped never-overwritten backups, reversible restores (M1-C batch 1)
- companion/routers/: chat (raw + character mode), characters, personas, threads, settings, shared auth dependency (M1-B)
- companion/server.py: app factory wiring all routers; /health; static UI mount last (v0.2.0-m1b)
- config/system_prompt.md: base prompt (editable via API with backups); config/characters/companion.yaml, config/personas/default.yaml seeded
- tests/: test_core.py, test_settings.py, test_routers.py - all pass
- .gitignore: data/threads/ excluded (personal conversation data)

## M0-B (2026-12-02)

- companion/core/inference.py: OpenAI-compatible client; API_KEY_FILE primary, best-effort key discovery in STUDIO_AUTH_DIR; key content never logged
- companion/server.py: FastAPI app - /health, /api/inference/models, /api/chat (X-Auth-Token gated), static UI at /
- companion/main.py: real startup with port-conflict check
- ui/index.html: minimal web chat UI
- run.bat: fixed to `python -m companion.main` (old form failed with ModuleNotFoundError)
- config/system.yaml: paths now relative to project root (portable)
- Verified: config load, server startup, token gate, port conflict, bad-key handling, real chat round-trip

## M0-A (2026-12-01)

- Initial project structure created at D:\JeanetteCompanion
- Configuration system: system.yaml, character.yaml, user_profile.yaml, tools.yaml, schedule.yaml
- .env with UI auth token and server settings
- companion/config.py: YAML + dotenv loader
- companion/main.py: skeleton entry point (verifies config loads)
- Documentation: README, ARCHITECTURE, ROADMAP, STATUS, INTERFACES, SETUP
- .gitignore: excludes venv, data, models, .env, databases
- requirements-base.txt: minimal deps (fastapi, uvicorn, pyyaml, dotenv, websockets, httpx)
