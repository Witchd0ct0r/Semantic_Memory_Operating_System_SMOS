# Handoff — retrieval fixes, block reads and verify built — 2026-12-11 2200

## State
Project 2 of the tool-review triage is built and committed on `main` (not pushed, not tagged; version still 0.5.0; rich blocks and session 13's
SYS.2 work are also unreleased). Full suite **1275 passed**. Real server (fresh store): **19/19** (`docs/retrieval-verify-verification.md`, script
`docs/runbooks/scripts/e2e_retrieval_verify.py`). The test server was stopped; nothing is running.

## Completed this session
- Segmenter: no sentence boundary after English/German abbreviations; `POST /documents?force=true` re-cuts an unchanged document.
- `GET /nodes/{node_id}/blocks` (shared reader `smos/memory/block_reader.py`); `text=false` is the table of contents.
- `/query` and `/recall` (hybrid, repo): `dedupe_blocks`, `segments_only`, `compact`, `block_text`; `/requirement-context`: `dedupe_blocks`.
- `POST /verify` with the five statuses; the agent playbook now says verify before citing.
- Docs: query guide (Reading blocks, Verifying quotes, Shaping the result), parser guide (`force`), API.md, known limits, playbook.

## Next steps (in order)
1. **Decide the fixed-window finding.** Coherent long blocks have no similarity valley, so the segmenter uses fixed 700-character windows that cut mid-sentence;
   that is the main cause of review item P-5, and the abbreviation guard does not touch it. Proposed fix: pack whole sentences up to 800 characters before
   falling back to fixed windows (single sentences over 800 still fall back). It changes boundaries for every long block, so run a retrieval-quality check
   (`tests/bench_retrieval.py` style, no company data in the repo) before shipping, and offer `force` to re-cut existing documents.
2. **Project 3:** intra-document reference edges ("see 5.2", "Annex E"), missing-norms report (unresolved `cites` targets), obligation (shall/must) index.
3. Governor: decide the release (rich blocks, SYS.2, this project are all unreleased); give `docs/guide/parser-brief-rich-blocks.md` to the parser work;
   v0.5.0 Debian rollout and the issue-submission endpoint are still open from earlier handoffs.

## Open items
- Parked: `match_count` beside `total`; cross-lingual retrieval.
- Not SMOS: `smos.py`, the `smos-readonly` skill (encoding flag, session log, SKILL.md notes). The new endpoints are what that client should call (`blocks`, `verify`).
- Not measured: latency of `block_text` and `verify` on a large store; quality effect of the abbreviation guard.
- Use `rtk proxy python -m pytest ...` to see real pytest output.

## Key decisions
- Approach A: two new endpoints plus options on existing ones; no migration, no new storage.
- `verify`: whitespace-only normalisation, reported as such; derived blocks refused; no Unicode folding.
- `compact` nulls the repeated summary fields (keys stay); `block_text` lives in `metadata`; the 200-block cap applies to text reads only.
- Inline work on `main`, inline self-review, no subagents.
