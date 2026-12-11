# Handoff — references, missing documents and obligations built — 2026-12-12 0100

## State
Project 3 of the tool-review triage is built and committed on `main` (not pushed, not tagged; version still 0.5.0). The triage is now finished apart from the
parked items. Unreleased on `main`: session 13's SYS.2 traceability, rich blocks, retrieval fixes and verify, sentence packing, and this. Full suite **1307 passed**.
Real server **22/22** including the schema 6 to 7 upgrade (`docs/refs-missing-obligations-verification.md`, script
`docs/runbooks/scripts/e2e_refs_missing_obligations.py`). No server or background process is running.

## Completed this session
- `GET /api/v1/missing-documents`: cited but never ingested documents, who cites them (`tag`, `edge_type`, paged).
- `GET /api/v1/nodes/{node_id}/obligations`: shall/must/muss/soll... sentences with block, clause, role, exact offsets (`role`, `ordinals`, paged); computed on request.
- Block `refs` (parser-supplied), migration 7 (`block_refs`), exact clause resolution within one document, `refs` and `referenced_by` on `GET /nodes/{id}/blocks`.
- Docs: query guide (Obligations, Missing documents, refs on block reads), parser guide and parser brief (`refs`), playbook (rules 7 to 9), known limits, API.md.

## Next steps (in order)
1. **Governor: decide the release.** Five bodies of work are unreleased. Follow `docs/RELEASING.md` (version bump, tag); the Debian update runs the migrations 4 to 7
   (back up first; the runner writes `metadata.db.bak-v<n>`). Then re-send documents with `?force=true` to re-cut them with the packing segmenter and to fill blocks,
   rich fields and references (send `summary` and links again; segment ids change).
2. Give `docs/guide/parser-brief-rich-blocks.md` to the PDF parser work: clauses, table grids, equations, figures, `quality`, `role`, `refs`.
3. Update the `smos.py` client / `smos-readonly` skill (outside this repo): `blocks`, `verify`, `missing-documents`, `obligations`, the query options, encoding-safe output.
4. Still open from earlier handoffs: v0.5.0 Debian rollout, the issue-submission endpoint, confidence benchmarks.

## Open items
- Parked: `match_count` beside `total`; cross-lingual retrieval (needs a model decision and a benchmark).
- Not measured on a large store: `missing-documents`, `obligations`, `block_text`, `verify` latency; real-corpus effect of packing and the abbreviation guard.
- "ist zu" / "sind zu" in the obligation list also mean "too" (false positives possible; documented).
- Tests that need `cites` must register the requirements adapter themselves: other tests reset the adapter registry.
- Use `rtk proxy python -m pytest ...` for real pytest output; write files with backslash escapes via the Write/Edit tools, not shell heredocs.

## Key decisions
- References are parser-supplied; SMOS only resolves them (exact normalised clause, same document). Cross-document references stay `cites` with anchors.
- Obligations are computed per document on request, not stored; a corpus view is a loop over `GET /documents`.
- Missing documents covers every edge type, not only `cites`.
- Inline work on `main`, inline self-review, no subagents.
