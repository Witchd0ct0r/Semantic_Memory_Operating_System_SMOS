# Handoff — rich blocks built, retrieval fixes next — 2026-12-11 1900

## State
Project 1 of the tool-review triage is built and committed on `main` (not pushed, not tagged; version still 0.5.0). Full suite **1237 passed**.
Verified against a real server on a 0.5.0 store upgraded in place: 15/15 (`docs/rich-blocks-verification.md`, script
`docs/runbooks/scripts/e2e_rich_blocks.py`). The test server was stopped; nothing is running. Session 13's SYS.2 work is also still unreleased.

## Completed this session
- Reviewed the tool review (tables, equations, figures, clause path top priority). Design: `docs/superpowers/specs/2026-12-11-rich-blocks-design.md`; plan: `docs/superpowers/plans/2026-12-11-rich-blocks.md`.
- Contract: `clause`, `heading_path`, `role`, `quality`, `derived`, `table` / `equation` / `figure` details; block types `equation`, `figure`; validation quarantines bad grids, blank descriptions, details on the wrong type; size cap counts rich text.
- Store migration 6 (nullable columns on `document_blocks`), `save_blocks` takes dicts, hits carry `block_clause` / `block_heading_path` / `block_role` / `block_quality` / `block_derived`, `include=blocks` returns `details`.
- Docs: parser guide ("Rich blocks"), query guide, `docs/API.md`, known limits, new `docs/guide/parser-brief-rich-blocks.md`.

## Next steps (in order)
1. Governor: give `docs/guide/parser-brief-rich-blocks.md` to the PDF parser work; decide the release (this plus session 13 are unreleased).
2. **Project 2** (brainstorm briefly, then spec/plan): abbreviation-aware segmenter ("e. g." cuts), `dedupe_blocks` and `segments_only` on `/query` and `/requirement-context`, a compact output option (repeated `document_summary`), `verify` (bulk quote check; refuses `derived` blocks as evidence), per-document toc, batch block read.
3. **Project 3**: intra-document reference edges ("see 5.2", "Annex E"), missing-norms report (unresolved `cites`), obligation (shall/must) index. Needs clause numbers from parsers first.
4. Still open from before: issue-submission endpoint (brainstorm first), v0.5.0 Debian rollout, confidence benchmarks.

## Open items / blockers
- Parked: `match_count` beside `total`; cross-lingual retrieval (needs a model/benchmark).
- Not SMOS: `smos.py` and the `smos-readonly` skill (encoding, session log, SKILL.md notes on `total` and the German twin rule) live in another repo. The review's claim that `CLAUDE.md` says tags are only a boost is not in this repo.
- The parser brief is untested against the real parser. Size/latency of the new columns not measured.
- Use `rtk proxy pytest ...` to see real output; the rtk hook hides pytest output otherwise. `python -I` ignores `PYTHONPATH` (bit the e2e seed once).

## Key decisions
- Approach A (additive block fields); no image storage, figures are pointers plus parser descriptions, always `derived`.
- Hits carry scalar rich fields only; details come from `include=blocks`.
- Docs say "rich blocks", not a version number, because the next version is undecided.
- Worked inline on `main`, no reviewer subagent; whole-branch review was an inline self-review (found and fixed the payload size cap gap).
