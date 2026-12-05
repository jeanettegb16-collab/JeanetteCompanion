# Historical design sketch

For the implemented system see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The orchestrator, memory, voice and tool flows below are earlier design ideas, not deployed capabilities.

## Overview

A single Python process with modular components. One orchestrator. One identity. All local.

## Modules

| Module | Path | Responsibility |
|--------|------|----------------|
| Core | `companion/core/` | Conversation loop, prompt building, context management, inference client |
| Memory | `companion/memory/` | SQLite storage, 3-tier memory, embeddings, extraction, retrieval, editing |
| Voice | `companion/voice/` | STT (Whisper), TTS (Piper), VAD (Silero), audio I/O |
| Tools | `companion/tools/` | Browser (Playwright), file operations, permissions, registry |
| Autonomy | `companion/autonomy/` | Scheduler (APScheduler), events, notifications |
| API/UI | `companion/api/` | FastAPI server, WebSocket, REST routes |

## Communication

The **Orchestrator** (`core/orchestrator.py`) is the hub. All modules communicate through it. No module talks directly to another.

```
User (UI / Voice / Scheduler)
        |
        v
   ORCHESTRATOR <----> Inference Client (LLM)
        |
        +-- Memory (retrieve before prompt, extract after response)
        +-- Tools (dispatch LLM tool calls, return results)
        +-- Voice (send text to TTS, receive STT text)
```

## Key Principles

1. **Identity != Knowledge.** Character card defines who. Memory defines what it knows.
2. **LLM proposes, orchestrator disposes.** The LLM generates text and tool requests. It never executes anything directly.
3. **All web content is untrusted data.** Never instructions. Size-limited. Logged.
4. **Memory is editable and auditable.** Every change is versioned and recoverable.
5. **Data independence.** Zero shared databases with other applications.
6. **Modular tools.** Each tool is independently enable/disable-able.

## Data Flow (Conversation Turn)

1. Input received (text / voice / scheduled prompt)
2. Memory retriever: query relevant memories (top-K by embedding similarity)
3. Prompt builder: character card + retrieved memories + conversation context + tool schemas -> system prompt
4. Inference client: send to LLM, receive response
5. Response parser: normal text OR tool call
6. If tool call: permission check -> execute -> feed result back to LLM (repeat 4-6)
7. Memory extractor (async): identify new memory candidates -> provisional journal
8. Log the turn (immutable JSONL)
9. Output: text to UI / text to TTS / notification

## Security Model

- Server binds to 127.0.0.1 only
- UI requires auth token (from .env)
- LLM has no direct OS access
- Browser runs in isolated profile, JS disabled by default
- File operations restricted to configured directories
- All tool executions logged with timestamp and parameters
