# Jeanette's Companion

A persistent, locally hosted AI companion. Lives on this machine. Knows its user. Remembers, talks, looks things up, and reaches out on a schedule.

## Status

**M0-B complete.** FastAPI server, OpenAI-compatible inference client, key handling, and a minimal web chat UI work end-to-end against a local model. Next: context-limit verification, then M1 (character & basic conversation).

## Quick Start

```bat
:: Double-click or run:
run.bat
```

Or manually:

```bat
cd /d D:\JeanetteCompanion
call venv\Scripts\activate
python -m companion.main
```

## Configuration

All settings live in `config/`:

| File | Purpose |
|------|---------|
| `system.yaml` | Server, inference endpoint, context budgets, paths |
| `character.yaml` | Who the companion is (personality, tone) |
| `user_profile.yaml` | What it knows about you (deliberately minimal) |
| `tools.yaml` | Tool permissions (browser, files) |
| `schedule.yaml` | Autonomy schedule |

Environment-specific values (API key file path, auth token) are in `.env` (gitignored).

With the server running, open <http://127.0.0.1:8600/> for the chat UI (asks for the UI token once, then remembers it).

## Project Structure

See `ARCHITECTURE.md` for the full design. See `ROADMAP.md` for milestone tracking.
