# Companion architecture — M1.2 Batch 3

## System overview and repository organization

Companion is a single-process, local-first FastAPI application with native browser modules. Chat is primary; Character Studio, Persona Studio, System Prompt, Inference and Appearance are separate workspaces. Assets ship locally without a CDN or frontend build. Generation needs a reachable OpenAI-compatible provider; a remote provider receives the prepared conversation. Prompt continuity, request inspection and bounded V2 interchange are implemented. Streaming, presets, full diagnostics, memory, voice, retrieval, tools and autonomy are not. See the [milestone plan](M1.2.md) and [Batch 3 contract](BATCH3-CONTRACT.md).

```text
ui/index.html → ui/js/app (unlocked session) → Chat | Studios | Settings
                           ↓ same-origin, header-authenticated API
companion/main → server.create_app → routers → core services → local files
                                       chat/inspect and chat → preparation
                                       chat → InferenceSettings delivery → provider
                                       chat → threads → artwork archive
```

`config.py` resolves configuration. `core/` owns persistence, path checks, prompt preparation and provider I/O; `routers/` maps API requests and errors. `ui/css/` owns presentation. `tests/` contains Python and browser fixtures; `docs/review/` contains synthetic evidence, not user exports.

## Inference request lifecycle

1. Raw `POST /api/chat` retains its passthrough behavior and 512-token output default; the UI's raw transcript is ephemeral. Character sends and inspection validate new turns and use the thread mutation gate. New conversations capture the selected character, persona, global prompt, context limit and selected model ID; continuations resolve the active binding, without rereading live prompt fields or silently substituting identities.
2. `core/preparation.py` is the sole character request-preparation path. It consolidates authored layers into one leading system message, applies generation precedence, and fits a chronological suffix of complete history groups after reserving output space (1024 by default). The UTF-8 estimate is not provider tokenization. Inspection returns the outgoing payload and evidence, not authentication headers or a provider-template trace. A supplied `inspected` hash guards against payload drift before turn persistence. The reduced library preview uses the same preparation with the configured context limit.
3. Accepted user turns are written **before** provider I/O; an assistant reply is written only when usable text is returned. Appends are atomic individually, not as one whole turn. Provider failure is 502, concurrent mutation 409, and corruption/write failure 500. Reads stay available during generation. Leaving the view or locking the UI does not cancel upstream inference. No streaming, restart resumption or general automatic generation retry.

## Managed local inference

One process-local manager runs engine-specific adapters using machine-local executable paths and discovery roots. Hardware inventory separates RAM from dedicated VRAM. NInfer preflight checks reported allocations before startup. llama.cpp startup fitting is not a standalone forecast. The watchdog only stops owned children, and reserves are not an OS quota. Chat provider settings remain separate. See [setup and limits](LOCAL-INFERENCE.md).

## Data and persistence

- Character/persona IDs are validated YAML filename stems. Studios merge editable fields, reject stale edit/delete revisions, and back up prior files; deletion moves records to `.deleted/` and restore refuses active ID conflicts. A default-persona selection is stored in `.default-persona`; when a saved selection is missing, omitted persona uses `default` if available, otherwise anonymous. Fully captured conversations can continue after library deletion.
- The global prompt is plain text: missing uses the shipped default, exact empty omits the global layer, and whitespace-only edits/restores are rejected. Empty backups can be restored. Settings are serialized in one process; writes use fsynced same-directory temporary files and atomic replacement. Typed backups go to `paths.backups` when configured; the previous effective backup directory remains readable and restorable without migration.
- The JSONL envelope remains v1: original metadata followed by messages. An immutable `binding_revisions` map holds captured prompt/presentation revisions; `active_binding` selects the current revision and each new message stores its own `binding_ref`. The original header, including `artwork`, is not updated by rebinds and still attributes legacy messages without refs. Legacy generation needs explicit initialization; there is no migration on GET. Corrupt files fail validation and are not rewritten. Keep threads and their artwork archive together when copying. No cross-process writers or power-loss durability certification.
- Managed artwork assignments store role-specific SHA-256 digest and framing, or explicit null to suppress same-slot legacy fallback. Dossier and conversation background are independent; a legacy background may still supply the dossier. Original bytes are published once under `threads/artwork/<digest>` through a fsynced temporary file and a no-clobber hard link. Preview may archive originals but does not write a thread or identity. Failed saves and abandoned previews can leave unreferenced objects.
- `preferences.json` v1 stores non-secret layout/presentation. v0 migrates in memory; an explicit PATCH writes. Malformed/unknown versions are preserved. Provider settings and credentials have their own record and lock.

## Security model

The local machine/user and configured roots are trusted; browser input, imported media and provider output are not. `/health` and static UI are public, not the application data tree. Protected APIs require `X-Auth-Token`; empty configuration fails closed. The unlocked tab keeps its token in session storage or memory; lock clears it. The token grants single-user library access, not per-thread permission. Containment is not a defense against a hostile local process swapping files during I/O.

Provider URL validation permits remote HTTPS or loopback HTTP, without embedded credentials, queries or fragments. Saved Windows keys are current-user DPAPI-protected and URL-scoped; legacy server-side discovery is separate. Provider requests do not follow redirects or trust environment proxies. Credentials are not stored in thread bindings or transmitted in inspector/export responses. Do not include keys, browser storage, private transcripts or inspected request payloads in diagnostic material.

Archive media delivery requires authentication, verifies digest and raster signature, and sends no-store/nosniff with sandbox CSP. Managed uploads and PNG card imports use byte, decoded dimension, frame and cumulative pixel limits; contained legacy media is byte/signature screened, not fully decoded server-side. CCV2 extensions and character books are retained as inert data, not executed or retrieved. Model and imported strings are rendered as DOM text with limited emphasis; no remote image embeds or executable markup.

## Frontend architecture and accessibility

`app.js` owns workspace selection and the abortable unlocked session. Studio navigation guards unsaved drafts before replacing or leaving the editor. `api.js` enforces same-origin app API paths and refuses redirects. `chat.js` owns transient selections, bindings, scroll anchoring and send state; `inspector.js` displays the server-prepared request. Saved messages use their captured names and artwork, never current library art. `message.js` leases shared object URLs, bounds the idle cache and revokes URLs on lock; detached avatars and stale dossier reads do not update the view. Backend liveness, provider verification and model indicators remain distinct.

`layout.js` coalesces preferences and serializes PATCHes. The CSS keeps a fixed composer, independent panel overflow and responsive drawers. Splitters support pointer and keyboard; focus mode restores widths, drawers return focus, and reduced-motion/high-readability settings remain independent of provider settings.

## Architectural invariants

Keep Chat primary, with no mandatory cloud service or frontend build. Do not expose provider secrets, silently discard drafts or persisted data, refresh identity without confirmation, rewrite historical attribution, or destructively transform original artwork. Keep protected media authenticated and imported/model content inert. Inspection must use actual server preparation and distinguish estimates from measured or unavailable values. Preserve persistence, security and browser regressions.

## Decision records

These record current rationales and the disposition of earlier decisions, not reconstructed original motivations.

| ID / status | Decision and rationale | Invariant or reconsideration trigger |
|---|---|---|
| 01 Accepted | Keep FastAPI and file persistence for one local process; a DB rewrite would disrupt existing archives without a measured need. | Preserve data; revisit for measured scaling or multi-process writes. |
| 02 Accepted | Keep native modules and Chat central; configure in separate workspaces rather than adopting a SPA stack or cloud shell. | No build or CDN; revisit on demonstrated maintainability or accessibility gaps. |
| 03 Accepted | Consolidate logical prompt layers into one leading system message; trailing system messages are not universally supported. | Revisit only with tested provider capabilities. |
| 04 Accepted | Separate credentials from preferences and scope Windows DPAPI keys to the provider URL. | Do not export plaintext keys; review a separate non-Windows secret store if needed. |
| 05 Accepted, delivered in Batch 3 | Extend original artwork bindings with immutable prompt and presentation revisions. Mutable paths and live prompt reads break history. | Explicit refresh/rebind affects future messages only; never infer legacy prompt history. |
| 06 Accepted, partial | Prefer recoverable deletion over immediate unlinking. Studio trash is implemented; thread deletion and asset retention policy remain future work. | No purge without retention and reachability rules. |
| 07 Accepted | No memory, tool execution or autonomous operation in M1.2. Speculative adapters enlarge the trust boundary. | Revisit only after audit and explicit milestone approval. |

## Testing and verification

Run `venv/Scripts/python.exe -m unittest discover -s tests` from the repository root. On Windows point `TEMP`, `TMP` and `TMPDIR` at a disposable D: directory. The suite includes the former standalone checks alongside continuity, interchange, Studio and HTTP transport coverage. [Chromium smoke and screenshot instructions](M1.2.md#batch-a-browser-review) use disposable synthetic archives, rasters and a loopback HTTP fixture. The browser suite covers restart, stale view responses, draft guards, lock, navigation and responsive rendering. It is not cross-browser, assistive-technology or subjective visual sign-off. A real provider test is separate: model listing alone does not count as generation; use nonprivate synthetic input and do not record credentials or private payloads.

## Known limitations, debt and future extensibility

| Area | Remaining work or boundary |
|---|---|
| Prompt and budget | Batch 3 closed live-prompt continuity and the obsolete history trimming path; retain the new draft/output protection. Provider-template fit and exact tokenizer counts are still not guaranteed. |
| Corrupt bindings and revision retention | Corrupt files are preserved and reported, without a recovery workflow. Full JSONL reads/rewrites and revision growth need measurement before choosing recovery and retention policies that preserve old attribution. |
| Artwork garbage collection | No collector. Establish reachability across active identities, trash, backups and threads before deleting objects. Uncaptured legacy art cannot be reconstructed; unsupported or missing objects fall back. |
| Legacy media and memory | Legacy sources have no full decode bound; managed uploads do. Measure long sessions: the idle object-URL cache is bounded, but active leases and decoded images are not a global memory cap. |
| Filesystem and clients | Retry handles transient Windows replacement conflicts; extended UNC aliases still need compatibility work. Atomic replacement is not a power-loss test; broader accessibility and browser verification remain open. |
| M2 and later | Memory/RAG would contribute explicitly budgeted prompt input. Voice must use verified turns and replies; tools and autonomy need separate permissions, cancellation and audits. No speculative plugin API or implementation in this batch. |
