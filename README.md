# Jeanette's Companion

A persistent, locally hosted AI companion. Lives on this machine. Knows its user. Remembers, talks, looks things up, and reaches out on a schedule.

## Status

**M1 complete** (M1-B done, M1-C batch 1 done). Character-mode chat works end-to-end: character cards, user personas, prompt assembly, and crash-safe thread persistence, all covered by the test suite. Server reports v0.2.0-m1b. Next: context-limit verification, then M2 (memory). See `STATUS.md`.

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
