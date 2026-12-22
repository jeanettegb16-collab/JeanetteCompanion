# Batch 3 review handoff

Historical Batch 3 verification against baseline `7391ac3`. Local screenshots are excluded from publication.

## Implementation

- Immutable thread-owned prompt/presentation revisions and per-message references, retaining original identity headers and content-addressed artwork.
- Explicit legacy initialization, component refresh and rebind with active/candidate revision checks. Captured prompts survive source edits and deletions.
- Shared authoritative preparation for inspection and send, supported prompt fields, one-pass placeholders, deterministic precedence, sampling overrides and conservative context budgeting.
- Closeable on-demand inspector, generation controls and revision review. JSON/PNG V2 import preview/export, guarded replacement and inert extension retention.

See BATCH3-CONTRACT.md for schemas and limits.

## Verification

- Corrected checkpoint accounting: core/router/settings contributed 28/13/17 checks; the other six suites contributed 2/2/4/4/4/5, for **79** total. The correction pass retains or retargets all 79 and adds nine; **88** pass together with `venv/Scripts/python.exe -m unittest discover -s tests`. Chromium smoke/restart was also rerun on D:. Pillow was introduced in Batch 2 (`7391ac3`), not Batch 3; the correction run used the existing Pillow 12.3.0. The remaining evidence below is from the original handoff.
- **50 stress runs**, each 32 concurrent empty-archive publications: one exact object and no temporary residue.
- Chromium 159.0.8154.6 smoke and process-restart lifecycle passed at desktop/narrow widths. Covered captured identity after source deletion, exact inspector payload, explicit refresh confirmation, PNG round-trip import, JSON export, legacy GET compatibility, restart persistence and old workspace regressions. Past screenshots were inspected through OCR; these are not cross-browser or subjective visual acceptance.
- **Live provider, separate:** configured loopback provider returned a nonempty synthetic reply through the new preparation/send_payload path. No user threads, credentials or configuration were changed. Model listing is not counted as a chat test.

## Remaining limitations

Legacy historical prompt content remains unknown; initialization adopts current content only explicitly. Sampling support is provider-dependent, not guessed. UTF-8 estimates are not exact tokenizer counts and cannot certify provider-template fit. V2 import has strict size/type constraints; native instruction defaults may replace a custom instruction. Extra multi-turn openings and arbitrary native YAML fields are not exported interchangeably. V1/V3, retrieval, summarization, streaming and comprehensive presets remain excluded.

## Independent review targets

1. `companion/core/bindings.py` and `threads.py`: revision integrity, original attribution, legacy compatibility and lifecycle.
2. `companion/core/preparation.py` and `routers/chat.py`: precedence, optional sampled parameters, output reservation, draft/hash precondition and raw compatibility.
3. `companion/core/card_v2.py`, Studio preview/import/export routes and `inspector.js`: untrusted data, PNG metadata, no credential exposure, confirmed replacement and stale preview handling.
4. `tests/test_continuity.py`, `test_card_v2.py`, the extended inference HTTP fixture and browser harness. Preserve unrelated working-tree changes and review them separately.
