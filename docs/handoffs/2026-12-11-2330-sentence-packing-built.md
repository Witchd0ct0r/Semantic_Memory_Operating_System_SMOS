# Handoff — sentence packing built — 2026-12-11 2330

## State
Sentence packing is built and committed on `main` (not pushed, not tagged; version still 0.5.0; rich blocks, retrieval fixes/verify and session 13's SYS.2
work are all unreleased). Full suite **1284 passed**. Before/after check accepted (`docs/segment-packing-verification.md`, script
`docs/runbooks/scripts/segment_packing_check.py`). No server or background process is running.

## Completed this session
- Segmenter: an oversized chunk with no topic valley is cut at sentence ends (greedy, up to 700 characters), then at line breaks, then fixed windows
  only for a single line over 700. Packing to 800 was tried first and lowered recall@5; the Governor approved 700.
- Check on generated data: sentence-intact 0.39 to 1.00, row-intact 0.54 to 1.00, recall@5 0.694 to 0.738 (4 seeds, 160 needles, pooled).
- Docs: parser guide, known limits; design doc records the 800 to 700 change.

## Next steps (in order)
1. **Project 3:** intra-document reference edges ("see 5.2", "Annex E"), missing-norms report (unresolved `cites` targets), obligation (shall/must) index.
   Brainstorm first; clause numbers from parsers are a prerequisite for the first and third.
2. Governor: re-send existing documents with `?force=true` to re-cut them (ids change, segment summaries and links are dropped; send `summary` again);
   decide the release (four unreleased bodies of work); give `docs/guide/parser-brief-rich-blocks.md` to the parser work.
3. Still open from earlier handoffs: v0.5.0 Debian rollout, the issue-submission endpoint, confidence benchmarks.

## Open items
- Parked: `match_count` beside `total`; cross-lingual retrieval.
- Not SMOS: `smos.py` / the `smos-readonly` skill (use `GET /nodes/{id}/blocks`, `POST /verify`, the new query options).
- Not measured: real-corpus effect of packing and of the abbreviation guard; ingest cost of about 11% more segments.
- Use `rtk proxy python -m pytest ...` for real pytest output. When writing files with backslash escapes from a shell heredoc, use the Write/Edit tools:
  `\n` sequences were turned into real newlines twice this session.

## Key decisions
- Pack target 700 (the old window), not 800: measured, not assumed. The 800 limit still decides whether a chunk needs cutting.
- Acceptance rule applied to pooled seeds because one document is 0.025 of recall at 40 needles per seed.
- Inline work on `main`, inline self-review, no subagents.
