# M1.2 Batch 2 review: Native Studios and global prompt

Historical checkpoint report. For the subsequent behavior and test totals, see the [Batch 3 review](../batch3/README.md).

Baseline: `73c659b`. This checkpoint contains Batch 2 only. It continues the existing FastAPI, YAML/JSONL, native browser modules and Seraphis presentation; there are no migrations to run or production frontend build steps.

## What to review

- Character and Persona Studios: create, edit, duplicate, find by name/ID/tags, select for a new conversation, soft-delete and restore. Persona default persists independently. Draft changes are protected on navigation, Cancel and lock. Review partial-merge validation, stable IDs and conflict handling in `companion/routers/studio.py`, and the form state in `ui/js/studio.js`.
- Managed artwork: role-specific slots, pick/drop, replacement, removal, preview and non-destructive position, scale, fit and aspect. Review containment and no-clobber publication in `companion/core/{paths,artwork}.py`, archived binding in `companion/core/threads.py`, and rendering/cache ownership in `ui/js/{chat,message}.js`. Library YAML stores digest/framing assignments; `meta.artwork.background` is optional within the existing v1 archive. Old threads are not rewritten. Pillow `>=12.3,<13` is the new runtime dependency.
- Global prompt: edit, save, cancel, load shipped default into the editor, back up and restore. An unset file uses the shipped default; an intentionally empty file omits the global layer. Test coverage asserts the saved text reaches the actual character request preparation path and inactive fields do not. Raw chat is unchanged. Review `companion/{core/prompt,routers/settings,routers/chat}.py` and `ui/js/system-prompt.js`.
- State files: native records remain YAML, recoverable deletions are under each library's `.deleted/`, `.default-persona` stores the persona choice, and typed backups retain prior files. Back up the entire artwork archive with the library and threads. See [architecture](../../ARCHITECTURE.md) for limits and decisions.

## Verification

- Windows project venv, Pillow 12.3.0: **73 checks passed** across seven Python suites. Native JS and Chromium harness syntax checks passed.
- On Windows, first-time concurrent publication reproduced a path comparison failure on D: before the fix. Python's fallback `realpath` could retain an extended drive prefix (`\\?\D:\…`) when a component appeared during resolution; `commonpath` interpreted that and `D:\…` as different drives. Only the comparison key is normalized; the resolved I/O path is preserved. Tests reject sibling, different-drive and same-root paths, and assert equivalent thread lock keys. **50 repeated runs** started from an empty archive, each issuing 32 publications, verifying one SHA-256-addressed file with exact bytes and no temporary residue. A failed thread publish leaves a safe unreferenced object, not a promoted thread.
- A distinct pre-existing D-drive JSONL replace issue was observed as transient Windows access denial. A bounded retry uses the same fsynced temp without holding the read lock during backoff. A focused test injects the denial and verifies successful atomic replacement and cleanup; persistent failure remains an error.
- Chromium `159.0.8154.6` tested disposable D-drive data and a synthetic HTTP provider at desktop and narrow sizes. It authenticated, created both records, uploaded distinct square avatars and a dossier, saved the prompt, generated a fixture conversation, edited artwork, exercised draft guard and Cancel, duplicated/deleted both records, and reopened their archived Chat in read-only mode with unchanged artwork hashes. After stopping and restarting the fixture process on the same data, it restored both records and a prompt backup, verified persisted defaults and artwork, and confirmed the archived thread could continue. Legacy/stale request behavior, lock-time URL revocation, no external network requests, sidebars, resize, palette and focus regressions also passed. Chat occupied 63% of the default desktop width.
- **Live provider, separate from the fixture:** the configured loopback provider returned a nonempty chat reply to the built-in synthetic connection check. No real thread, library record or prompt was edited. Configured data, thread/archive, character, persona and prompt roots were confirmed to resolve to D:.

Synthetic Chromium captures (no user data): [Character Studio](08-character-studio.png), [Persona Studio](09-persona-studio.png), [global prompt](10-system-prompt.png), [managed Chat and dossier](11-managed-chat-default.png), [restored Chat](12-restored-chat.png). The screenshot pixel check compared visible artwork against the full-color originals. Alternate palette, focus, expanded reading width and narrow captures are also produced by the [browser harness](../../M1.2.md#batch-a-browser-review). Rendered-image sampling is not subjective design sign-off or cross-browser testing.

## Disposition of Batch 1 findings

| Finding | Disposition |
|---|---|
| H-1 Publication / orphans | Confirmed publication race fixed and stress-tested. Orphans documented; purge deferred until complete reachability is available. |
| H-2 Externally changed legacy art | Existing limitation before capture; managed art is immutable. Legacy capture hashes the bytes actually written, not the source path. |
| H-3 `saved` lifetime | No unassigned branch found: character turn validation requires a nonempty accepted turn list, and a failed append exits before response construction. |
| M-1/2 Cache and URLs | Shared, reference-counted object URLs; bounded idle cache; lock cleanup and historical reuse verified. Active decoded memory is not a global cap. |
| M-3 Resource bounds | Confirmed for managed uploads: byte, dimensions, image-pixel and animation limits; legacy paths retain signature screening. |
| M-4 Dedicated artwork | Implemented as an independent display slot; managed background does not substitute for it. Defined legacy fallback remains. |
| M-5 Boolean preferences | No defect found; existing strict checks and regressions retained. |
| L-1 Unicode initials | Implemented grapheme segmentation where browser support exists. |
| L-2 Speaker attribution | Committed snapshot display names and role-specific hashes verified before and after archive reopening. |
| L-3 High-readability palette | Optional polish remains for Batch 5. No new visual rewrite in this batch. |

## Known limits and next approval gate

Prompt layers still read live records and global text; archived artwork and display attribution do not. Deleted identities leave a readable archive but block continuation until restoration. Advanced presentation, interchange, retention/purge, cross-browser accessibility and comprehensive resource profiling remain separate work. Batch 3 has not started: effective prompt snapshots, explicit refresh/rebinding, shared send/inspector preparation, generation settings, budgeting and V2 interoperability remain pending. No independent review was delegated in this session.
