# Module Interfaces

See [architecture](ARCHITECTURE.md) for the implemented system. The module sketches below predate M1.2 and describe design intent where they differ from the code.

## Implemented M1.2 Batch 2?3 HTTP interfaces

All routes below are relative to `/api` and require `X-Auth-Token`.

- `GET /studio/{kind}` lists active and recoverably deleted records; `kind` is `characters` or `personas`. `GET /studio/{kind}/{id}` returns editable fields, a revision, and legacy slot indicators.
- `PUT /studio/{kind}/{id}` accepts `{fields, revision?, duplicate_from?}`. An absent/null revision creates a record, optionally copying the source first. Updates and `POST /studio/{kind}/{id}/delete` use the returned revision; stale writes return 409. `POST /studio/{kind}/restore` accepts `{name}` using the deleted filename returned by the list. `POST /studio/personas/{id}/default` sets the active default choice.
- `POST /artwork` accepts bounded `application/octet-stream` raster bytes and returns `{digest}`. `GET /artwork/{digest}` returns verified original bytes, not a transformed render. Assignments and framing are stored in the identity record.
- `GET /settings/system-prompt` returns `{content, default_content, is_set}`. `PUT` accepts `{content}`; a zero-length string is intentional, not equivalent to a missing file. Whitespace-only content is rejected, but zero-byte backups can be restored.
- `GET /settings/backups` lists backups from `paths.backups` (if set) and the prior effective backup directory, without moving files. Entries from a separate prior directory carry `source: "legacy"`. `POST /settings/restore` accepts `{backup, source?}`; omit `source` to prefer the primary directory and fall back to legacy if absent, or send `"legacy"` to select that copy explicitly. The displaced settings file is backed up to the primary directory.
- `POST /chat/inspect` accepts the character-mode `/chat` body (an empty draft is allowed) and returns preparation evidence, `payload` and `payload_revision`. Send with `inspected: payload_revision` to require a match before persistence. Raw `/chat` is unchanged. `POST /prompt/preview` takes `{character_id, persona_id?}` and returns `{layers, assembled}` for the live library opening only, using the configured context limit.
- `POST /threads/{id}/binding` previews initialization, component refresh/rebind or override replacement. Confirmation adds `expected` and `confirm` from the preview's `expected` and `candidate`; stale candidates return 409. `GET /threads/{id}` retains original metadata: resolve current identities from `active_binding`, and message attribution from `binding_ref` (falling back to the original header only for messages without a ref).
- `POST /cards/import-preview` accepts bounded V2 JSON/PNG in `application/octet-stream` and returns `{fields, compatibility}` without creating a record. `GET /cards/{id}/export/{fmt}` returns V2 JSON or PNG (`fmt` is `json` or `png`). See the [Batch 3 contract](BATCH3-CONTRACT.md) for fields, precedence, compatibility policy and limits.

## companion.config

```python
load_config() -> dict
    Loads system.yaml + .env. Returns merged config dictionary.

get_project_root() -> str
    Absolute path to the repository root
```

## companion.core.inference (M0-B)

```python
class InferenceClient:
    def __init__(self, config: dict): ...

    async def generate(self, messages: list[dict], **kwargs) -> str
        Send chat completion request to LLM. Returns response text.
        Raises ConnectionError if LLM unreachable.

    def is_available(self) -> bool
        Check if LLM endpoint is responding.

    def get_context_limit(self) -> int
        Return the configured max context tokens.
```

## companion.core.orchestrator (M1)

```python
class Orchestrator:
    async def handle_user_message(self, text: str) -> str
        Full conversation turn: retrieve -> prompt -> infer -> extract -> log -> respond.

    async def initiate_autonomous_turn(self, schedule_prompt: str) -> str
        Scheduler-triggered turn.
```

## companion.memory.retriever (M2)

```python
class MemoryRetriever:
    async def get_relevant(self, query: str, top_k: int = 5) -> list[Memory]
        Embed query, search vector index, return top-K memories.
```

## companion.memory.extractor (M2)

```python
class MemoryExtractor:
    async def extract(self, conversation_turn: dict) -> list[MemoryCandidate]
        Parse LLM output for memory candidates. Run asynchronously.
```

## companion.tools.registry (M4)

```python
class ToolRegistry:
    def register(self, name: str, handler: callable, schema: dict): ...
    async def dispatch(self, tool_name: str, params: dict) -> str
        Check permissions, execute tool, return result string.
    def is_enabled(self, tool_name: str) -> bool: ...
```

## companion.autonomy.scheduler (M5)

```python
class CompanionScheduler:
    def load_schedule(self, config: dict): ...
    def start(self): ...
    def stop(self): ...
    def add_event(self, event: dict): ...
    def remove_event(self, event_id: str): ...
```
