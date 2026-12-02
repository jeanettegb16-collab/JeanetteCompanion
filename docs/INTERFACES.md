# Module Interfaces

Public APIs for each module. These are the contracts - what other modules can call.

## companion.config

```python
load_config() -> dict
    Loads system.yaml + .env. Returns merged config dictionary.

get_project_root() -> str
    Absolute path to D:\JeanetteCompanion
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
