# Companion architecture — M1.2 Batch 1

## System overview and repository organization

Companion is a single-process, local-first chat application. The browser needs the local server, not internet fonts, a JS build service or a CDN. Generation additionally needs the selected OpenAI-compatible provider; a remote provider receives the prepared conversation. The UI is not an inference engine. Chat and provider setup are the two workspaces today. Studios, prompt continuity, streaming, presets and full diagnostics are **not** delivered. See [batch contracts](M1.2.md).

```text
ui/index.html → js/app (unlocked session) → chat | inference | layout
                          ↓ js/api: same-origin header-authenticated fetch
companion/main → server.create_app → routers → core services → local files
                                      chat → prompt → InferenceSettings → provider
                                      chat → threads → artwork archive
```

`config.py` resolves configuration; `core/` owns file formats, path checks, prompt composition and provider I/O. `routers/` maps validated requests to those operations and HTTP errors. Add storage rules in core, not in DOM handlers. `ui/css/` owns layout and presentation; workspace modules belong under `ui/js/`. `tests/` contains isolated Python and browser harnesses. `docs/review/` contains synthetic review material, never user exports. Memory, voice, RAG, tools and autonomous scheduling are not running components.

## Inference request lifecycle

1. `app.js` unlocks via an authenticated API request. `chat.js` sends a draft to `POST /api/chat`. Raw mode passes caller-supplied history directly to inference; the UI's raw transcript is transient, not an identity-bound archive.
2. Character mode loads a card, validates new turns, acquires a nonblocking per-thread mutation gate. New threads resolve the selected persona (default or anonymous if omitted), freeze record/visual metadata and create the JSONL. Continuations read the transcript, use the bound persona when omitted, reject contradictory IDs, and still load **live** library prompt fields. Missing records do not authorize substitution.
3. The router persists accepted user turns **before** model I/O. `core/prompt.py` combines global text, character instruction, persona block and reminder into a leading system message, adds initial messages for a new thread, history and new turns. The optional memory argument is unused here. `fit_to_budget` estimates size and drops oldest non-system content; it is not a tokenizer or an output reservation guarantee.
4. Temperature: explicit request, else card, else 0.7. Request output limit defaults to 512; the character UI requests 1024. `InferenceSettings.chat` takes one provider snapshot per call and uses the requested or saved model. No secrets travel in a thread binding.
5. A successful nonempty assistant reply is appended by atomic thread rewrite; returned model information is recorded. A malformed success with no usable text is not persisted as a reply. Failed provider calls become 502, concurrent mutations 409, thread write/corruption failures 500. Reads remain available during generation. Each append is atomic, **not the whole turn**. Locking the UI, leaving a thread or aborting a GET does not stop upstream generation. No streaming, restart resumption or automatic retry.

## Data and persistence

- Character/persona IDs are YAML filename stems validated by `core/paths.py`. Records retain their original mappings. The global prompt is text. `core/settings.py` validates targeted edits/restores, takes typed backups, writes via same-directory replacement under a process-local lock. Backups are not version control for every runtime file.
- `data/threads/<id>.jsonl`: version-1 metadata first (IDs, captured character/persona mappings, timestamps, count, model), then role/content/time records. `core/threads.py` validates on reads and before writes, refuses duplicate IDs, replaces via unique temporary files. Broken files are reported, not silently repaired or promoted. Keep the archive directory including artwork together when copying. No multi-process write coordination or power-loss durability certification.
- Optional `meta.artwork = {version:1, character_avatar, persona_avatar, display}`. Values are lowercase SHA-256 of original bytes or null. `create_thread` derives them from contained library `avatar` paths and character `display` (otherwise `background`). Store objects once under `threads/artwork/<digest>` before publishing references. The binding is server-authored outside the raw YAML maps. Source edits, replacement and removal cannot change an existing digest. A crash between object publication and thread creation can leave an unreferenced object; nothing collects objects today.
- Role selects the character or persona from the **original** binding for every saved message. No per-message image copies. Old records without artwork are read as-is, using saved name or stable ID and initials, never guessing from a live file. **Batch 3 contract, not implemented:** treat today's binding as revision zero, add explicit refresh/rebind revisions with effective message boundaries, and bind resolved prompt/overrides to revisions. Never change attribution for earlier messages. Library deletion will be recoverable; it does not exist yet. Do not purge shared assets on record deletion.
- `preferences.json` v1 stores non-secret layout/presentation only. V0 reads migrate in memory; an explicit PATCH writes, malformed/unknown records are preserved. New optional keys: `palette` (seraphis/ember/readable), `effects`, `timestamps`, `avatar_size` (32–72 px), `measure` (52–120 ch). Old v1 fields remain. Older binaries may reject newer fields rather than rewrite them. Provider settings/credentials have their own record and lock, not a theme export.

## Security model

Intended trust boundary: a trusted local machine/user and server directories, untrusted browser input, media and provider output. `/health` and static UI are public, not the application data tree. Protected APIs require `X-Auth-Token`; empty configured token denies access. A tab session holds the UI token (or memory if storage unavailable); lock clears it. Any holder of this single-user token can access the library, not just one thread. Protect the host and use a trusted browser origin. No defense against a hostile local process swapping directories during I/O.

`inference_settings.py` validates saved URLs (remote HTTPS, loopback HTTP; no embedded credentials/query/fragment). New Windows keys are current-user DPAPI protected with URL scope; changing provider does not forward the old key. Legacy key-file discovery is separate, server-side. Provider HTTP does not follow redirects or trust environment proxies. Public state exposes configured/saved flags, not keys. Error handling avoids dumping upstream response bodies. Never include keys, browser storage, private transcripts or provider request dumps in diagnostics.

Artwork IDs are not file paths. Both library paths and archive paths must stay inside their roots; stored media has a byte limit (16 MiB), raster signature allowlist and hash check on delivery. `GET /api/artwork/{digest}` requires auth even if the digest is known, returns no-store/nosniff with sandbox CSP. No upload/import surface in this batch. Signature checks are **not** a full decoder, frame count or decompression bound: require stronger validation before accepting uploads. Model text is rendered via DOM text nodes, with limited emphasis only. No remote image embeds or executable imported markup.

## Frontend architecture and accessibility

`app.js` owns workspace registration and one abortable unlocked session; `api.js` enforces app-origin API paths and rejects redirects. `chat.js` owns transient selection, bound meta, history, list/open revisions, scroll anchoring and send state. A new saved conversation uses the response's authoritative binding. Historical cards do not consult live artwork. Unbound dossier previews can use the existing authenticated live media endpoint. `message.js` builds square identity images, initials, headers, copy action and optional saved timestamps. A promise cache shares immutable blobs across messages and the dossier; lock aborts requests and revokes URLs. DOM updates for detached avatars and obsolete dossier reads are ignored. Frontend status distinguishes backend liveness, configured model and actual provider evidence; there is no full diagnostics inspector.

`layout.js` applies immediate changes, coalesces pre-load changes and serializes preference PATCHes. `terminal.css` defines the grid, fixed composer, independent overflow and drawers. `seraphis.css` supplies semantic palette, reading measure, type, message/portrait framing and lighting. Neither assets nor prompt data are rewritten by themes. Expanded settings scroll inside the sidebar. Splitters support pointer/keyboard input; focus mode restores prior widths; narrow drawers support Escape and return focus. Reduced-motion/contrast environments suppress scanlines. High-readability and lighting controls are independent of provider settings.

## Architectural invariants

Chat stays primary; new controls must not consume progressively more of its viewport. No mandatory cloud service. Provider credentials stay server-side; no plaintext persisted GUI keys on Windows. No secrets in exports or diagnostics. No silent data discard, identity refresh, historical attribution rewrite or destructive artwork transform. Protected assets require auth. Imported/model content must not execute code. Any future inspector must use actual request preparation; label measured, estimated and unavailable diagnostics differently. Preserve security, persistence and browser regressions.

## Decision records

Original motivation is not reconstructed where undocumented. These are **current** rationales. An accepted direction marked *planned* is not an implemented feature.

| ID / status | Context and decision | Alternative; current rationale | Consequence / invariant; reconsider when |
|---|---|---|---|
| 01 Accepted | Keep FastAPI and local file persistence for a single-user process. | DB/service rewrite would disrupt existing YAML, JSONL and backups without solving a Batch 1 need. | Preserve data; revisit for measured scaling or multi-process writers. |
| 02 Accepted | Local-first native modules, Chat central, configuration in panels/workspaces. | SPA framework or cloud shell adds deployment cost. | No frontend build/CDN; revisit only for demonstrated maintainability or accessibility gaps. |
| 03 Accepted | Keep logical prompt layers; consolidate instructions into a leading system turn. | Trailing system instructions are not universally accepted by chat templates. | Preserve provider compatibility; reconsider with tested provider capabilities. |
| 04 Accepted | Separate provider credentials from preferences. Scope saved keys via Windows DPAPI. | Plaintext exportable settings would leak keys. | Current Windows user required; revisit for a reviewed non-Windows secret store. |
| 05 Accepted, partial | Extend the existing identity binding with original-byte digest references; freeze presentation separately from prompt fields. | Mutable paths lose history; per-message copies waste disk. | Keep archive with threads. Reconsider binding representation at explicit revision support, never by silently migrating to live data. |
| 06 Accepted, planned | Recoverable library/thread deletion; retain referenced assets. | Immediate unlink risks losing attribution and prevents undo. | Requires retention/reachability rules before purge; reconsider with explicit retention policy. |
| 07 Accepted | No memory, tool execution or autonomous behavior in M1.2. | Implementing speculative adapters now enlarges the trust boundary. | Revisit only after independent M1.2 audit and milestone approval. |

## Testing and verification

From repository root run `venv/Scripts/python tests/test_NAME.py` for `core`, `routers`, `settings`, `inference`, `preferences`, `artwork`. Some suites have standalone `main()` runners; unittest discovery alone is insufficient. They cover corruption, overlapping turns, scoped keys, settings integrity, legacy reads, digest retention, auth and preference rejection. `tests/browser_fixture.py` creates original local pixel artwork, a synthetic archive and a fake HTTP provider in temporary directories. [Browser setup and commands](M1.2.md#batch-a-browser-review); set `COMPANION_SCREENSHOTS` for PNGs and rendered-pixel checks. The smoke test blocks non-local HTTP and checks stale GET/POST handling, resize/restore, focus, input, drawer and lock. For real verification use Inference → Test saved connection: model listing alone is **not** a chat test. Send only a nonprivate synthetic prompt; report the category, not secrets. Headless Chromium is not cross-browser, assistive-technology or subjective visual acceptance.

## Known limitations, debt and future extensibility

| Classification / component | Impact or risk | Resolution / trigger |
|---|---|---|
| Intentional intermediate boundary — prompt | Visuals freeze; edits to live global/card/persona instructions can still change inference. No explicit rebind. Existing preview is not an authoritative inspector. | Batch 3: revision boundaries, effective prompts and shared preparation. |
| Confirmed budget limitation — `fit_to_budget` | Under extreme constraints the current loop can remove even the last non-system turn; estimation is not provider tokenization. | Batch 3: protect draft, reserve output and expose truncation. |
| Performance — JSONL rewrites / session image cache | Large histories require full reads/rewrites; distinct loaded blobs stay resident until lock. Cost not benchmarked. | Measure long-session memory/I/O before choosing eviction or storage changes (Batch 5). |
| Intentional compatibility limit — art | Uncaptured legacy portraits cannot be reconstructed. Invalid/oversized or unsupported bytes fall back. Unversioned live preview may differ before first save. | Never guess; explicit replacement in Studios. Review decode limits, BMP/AVIF legacy preview compatibility and orphan recovery in Batch 2. |
| Security assumption — local raster sources | File-size bound alone does not bound decoded memory; writable directories and same-user programs are trusted. | Bounded decoder/format policy before uploads and V2 import. |
| Untested assumptions — filesystem/clients | Atomic rename isn't an end-to-end power failure test; smoke coverage is one browser. | Restart/recovery, accessibility and broader client testing in Batch 5. |

Future memory/RAG would contribute explicitly budgeted prompt material; voice would supply user turns or consume verified replies. Neither should bypass identity resolution or persistence. Tool use and autonomy need separate permission, cancellation and audit designs; there is no implicit execution path in model text. No speculative plugin API is required now.
