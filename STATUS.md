# Development Status

The server reports `0.2.1-m1.2a`. M1 and M1.2 Batches 1-3 are implemented. Independent UX and architecture review is pending.

| Status | Capability |
| --- | --- |
| Implemented | Raw and character chat, character and persona Studios, global prompt editing, durable transcripts, binding revisions and explicit refresh/rebind, inspection, and generation overrides. |
| Partial | Character Card V2 JSON/PNG interchange has field and legacy limits. Context size estimates are approximate. |
| Experimental | [Local Inference](docs/LOCAL-INFERENCE.md) manages one NInfer or llama.cpp process. NInfer has native preflight. Memory protection is best effort. Standalone GGUF planning is unavailable. |
| Planned | Cross-conversation memory and retrieval, Companion tools/MCP execution, voice, autonomy, and later M1.2 workflow and hardening batches. |

See [tests](README.md#checkpoint-tests), [architecture](docs/ARCHITECTURE.md), and [roadmap](ROADMAP.md). Fixture tests do not validate live provider capabilities or subjective UX quality.
