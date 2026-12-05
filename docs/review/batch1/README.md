# Batch 1 independent review handoff

Baseline `8c28117`; resulting revision is the commit introducing this handoff (`git log -1 --diff-filter=A --format=%H -- docs/review/batch1/README.md`). To reproduce the exact changed-file list use `git diff --name-status 8c28117 <that-revision>`. No package, runtime dependency or dev-tool version changes. No user data, inference credentials, `.gitignore` or `lint-game.sh` in this delivery.

## What changed / where to review

| Files | Decision and review question |
|---|---|
| `companion/core/{artwork,threads}.py`, `companion/routers/threads.py` | `create_thread` publishes contained, size-bounded, original-byte SHA-256 objects before optional `meta.artwork` v1. Verify shared objects survive source replacement, legacy reads have no writes, and `get_artwork` cannot be used as a generic file server. Test `test_artwork.py`. |
| `companion/routers/chat.py`, `tests/test_routers.py` | Identity IDs must agree under the thread gate. Omitted persona uses the bound persona. Successful character POST adds `binding` and `saved_at` without changing raw chat. Check first-turn display, failed turns and overlapping continuations. |
| `ui/js/{chat,message}.js` | Speaker selection is by saved role and ID; no live portrait substitution. Inspect cached promise sharing, URL lifetime on lock, detached/stale consumers and missing-object fallback. Messages are still plain text with emphasis, not imported HTML. |
| `ui/index.html`, `ui/js/layout.js`, `ui/css/seraphis.css`, `companion/routers/preferences.py`, `tests/test_preferences.py` | Theme controls share the non-secret preference writer, not provider settings. Check real contrast, focus, touch targets and scrolling; initial controls are not the final theme editor. |
| `tests/browser_fixture.py`, `tests/browser_smoke.cjs`, PNGs here | Reproducible fake HTTP provider, two original full-color pixel portraits and separate planetary relay illustration. Check screenshots rather than treating a DOM assertion as a design review. |
| `docs/ARCHITECTURE.md`, root `ARCHITECTURE.md`, `docs/M1.2.md`, `ROADMAP.md` | Current architecture and ADRs distinguished from future designs. Verify the documented limits against actual code. |

## Browser evidence

Generated with Chromium headless shell 156.0.8078.4, localhost only. At 1440×900 default Chat measured **63%** of viewport width. The long conversation contains 24 alternating messages. Tests checked independent overflow, visible composer, keyboard and pointer resizing, reload persistence, switching workspaces, late replies, legacy fallback, reduced-motion scanlines and no external HTTP requests. A fresh bound conversation was also exercised. For default desktop captures the test reads the screenshots back, compares visible avatar/dossier center pixels to the originals and checks role-to-blob digests. These are specific checks, not a human aesthetic/accessibility sign-off.

| Capture | Subject |
|---|---|
| [1920×1080](00-desktop-1920.png) · [1440×900](01-desktop-1440-default.png) | Default Seraphis palette, identities, separate dossier, long transcript |
| [1280×720](02-desktop-1280-resized.png) · [appearance controls](02b-appearance.png) | Ember palette, resized panels, larger text and optional scanlines |
| [Focus](03-desktop-1280-focus.png) · [inference workspace](04-inference-setup.png) | Restorable full-width conversation and existing provider UI |
| [390×844 drawer](05-narrow-display-drawer.png) · [narrow conversation](06-narrow-chat.png) | Dossier drawer and unobstructed narrow chat |

## Verification and limits

- Windows project venv, individual test scripts: core 28, routers 13, settings 17, inference 4, preferences 4, artwork 2; all passed. See [test procedures](../../ARCHITECTURE.md#testing-and-verification) and [browser setup](../../M1.2.md#batch-a-browser-review). Set `COMPANION_SCREENSHOTS` to an empty output directory and compare results; installed Chromium can be selected with `COMPANION_BROWSER`.
- Separately, the configured **real provider** returned a nonempty response to `InferenceSettings.test_connection()`'s short synthetic chat. This was not a long-context, performance, private conversation or streaming test.
- Prompt content still comes from live configuration. Legacy avatars are unknowable; missing art shows initials. No cross-process concurrency guarantee, archive garbage collection, complete upload decoder, cache memory benchmark, cross-browser or manual assistive-technology certification. Review [debt and invariants](../../ARCHITECTURE.md) before extending the system.
- Next, only after approval: Batch 2 native Character/Persona Studios, recoverable deletion, managed uploads/non-destructive presentation, global system prompt editor and backup integration. Rebinding, effective prompt snapshots and the authoritative inspector belong to Batch 3. No M2 work.
