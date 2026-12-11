# Rich blocks — verification record (2026-12-11)

Design `docs/superpowers/specs/2026-12-11-rich-blocks-design.md`, plan `docs/superpowers/plans/2026-12-11-rich-blocks.md`.

## Suite

`pytest tests/ -q`: **1236 passed** after Task 4 (before the final size-cap fix); after it the contract and validation tests were re-run
(28 passed) and the full suite again: **1237 passed**.

## Real server, 0.5.0 store upgraded in place

Script `docs/runbooks/scripts/e2e_rich_blocks.py` (needs the tag `v0.5.0`, bundled embedding model, no network). It seeds a store with the
0.5.0 code, migrates a copy, starts `python -m smos.api.main` on the seeded store and always stops it. Result: **15/15 checks passed**.

| Check | Result |
|---|---|
| Seed store written by the 0.5.0 code at schema 5 | pass |
| Migration to schema 6 (about 0.01 s on one document), rich columns exist, `metadata.db.bak-v5` written | pass |
| Server starts on the migrated store | pass |
| Rich document (heading, table grid, equation, figure) ingests | pass |
| `include=blocks`: blocks tile the text; grid, role, equation source (backslash and unicode), figure `source_ref` with page and region, clause and heading path all round-trip; figure `derived` is true | pass |
| A query finds the figure through its description; the hit carries `block_clause`, `block_derived`, `block_quality` and no details | pass |
| A ragged table is quarantined with `blocks[0]:` in the message | pass |
| The pre-migration document reads `null` for every rich field with no error | pass |

A first run failed two checks because the seed script ran under `python -I`, which ignores `PYTHONPATH`, so the "0.5.0" seed used the new code and the
store was already at schema 6. The script now inserts the old path itself and asserts the seed is at schema 5. Lesson: with this repo installed
in editable mode, a version assert alone does not prove which code ran; check `smos.__file__`.

## Review (inline)

The author's whole-branch read found one gap: the 5,000,000-character payload cap counted only `text`, so a very large table grid or figure
description bypassed it. Fixed with a failing test first (`test_payload_size_cap_counts_rich_details`); `_block_chars` in `smos/ingest/contract.py`
now counts every rich field that carries text.

## Not verified

- Latency or size impact on a large store (not measured; the new columns are nullable and unindexed).
- Any parser actually emitting these fields: the parser brief is untested against the real PDF parser.
