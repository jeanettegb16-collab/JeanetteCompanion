# Changelog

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
