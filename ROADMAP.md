# Roadmap

## Milestones

| ID | Name | Status | Notes |
|----|------|--------|-------|
| M0-A | Foundation: structure, git, config, docs, venv | **Done** | completed 2026-12-01 |
| M0-B | Server + Inference: FastAPI, inference client, context test | **Done (context test pending)** | server + client done; incremental context test still open |
| M1 | Character & Basic Conversation | **Done** | M1-A core + M1-B routers + M1-C batch 1 (settings editing); 2026-12-04 |
| M1.2 | Companion Interface, Customization and Character Studio | In progress | See [batch plan and persistence contracts](docs/M1.2.md). |
| Local Inference | Managed local engines | Experimental | [Lifecycle, NInfer preflight and protection](docs/LOCAL-INFERENCE.md). |
| M2 | Memory System | Pending | Transcripts exist, not cross-conversation retrieval. |
| M3 | Voice (STT + TTS) | Pending | |
| M4 | Browser & Tools | Pending | |
| M5 | Autonomy (Scheduler) | Pending | |
| M6 | Full User Interface | Pending | |
| M7 | Hardening & Daily Driver | Pending | |

## M1.2 review gates

Batches 1?3 are implemented. See [Batch 2 verification](docs/review/batch2/README.md), the [Batch 3 contract](docs/BATCH3-CONTRACT.md) and [verification](docs/review/batch3/README.md). Batch 4, Batch 5 and M2 have not started.

Completed shell baseline ? **1 Visual and identity foundation** ? 2 Native Studios and global prompt editor ? 3 Prompt continuity and V2 interoperability ? 4 Conversation workflows ? 5 Customization and hardening ? independent read-only audit. Do not start the next batch or M2 automatically. [Architecture](docs/ARCHITECTURE.md) ? [Batch 1 review](docs/review/batch1/README.md).

## M0-A Checklist

- [x] Directory structure created
- [x] .gitignore
- [x] requirements-base.txt
- [x] .env (with UI token)
- [x] run.bat
- [x] config/system.yaml
- [x] config/character.yaml (placeholder)
- [x] config/user_profile.yaml (empty by design)
- [x] config/tools.yaml (all disabled)
- [x] config/schedule.yaml (disabled)
- [x] companion/__init__.py
- [x] companion/config.py
- [x] companion/main.py (skeleton)
- [x] Git initialized (first commit pending)
- [x] Venv created + base deps installed
- [x] M0-A test: `python -m companion.main` runs clean

## M0-B Checklist

- [x] companion/core/inference.py (explicit mode, reads key from file; optional discovery)
- [x] companion/server.py (FastAPI app, /health, /api/inference/models, /api/chat, static UI at /)
- [x] companion/main.py updated to start server
- [x] Port availability check at startup
- [x] Integration test: send prompt to LLM via our client (verified 2026-12-02)
- [ ] Context limit test: 8K -> 16K -> 32K -> 64K -> 128K (record latency/success)
- [ ] Update system.yaml with verified context limit
- [ ] Git commit
