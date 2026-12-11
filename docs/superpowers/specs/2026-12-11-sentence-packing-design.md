# Sentence packing for oversized chunks — short design

Date: 2026-12-11. Status: awaiting Governor approval. Follow-up to `2026-12-11-retrieval-fixes-and-verify-design.md` (see the finding in
`docs/retrieval-verify-verification.md`).

## Intent and why

The segmenter cuts at sentence boundaries only where adjacent sentences are dissimilar. A long block that stays on one topic has no such valley,
so it falls back to fixed 700-character windows that cut anywhere: mid-sentence, mid-word, after "z.". Coherent long norm text is the common case,
so most hits from long clauses start or end mid-sentence (review item P-5). Goal: when a chunk is too long, cut it at the largest natural unit
that fits, never in the middle of one.

## Goals / non-goals / anti-goals

- Goals: no cut inside a sentence unless a single sentence is longer than the limit; no cut inside a line unless a single line is; segments stay
  at most 800 characters; segments still tile the text exactly.
- Non-goals: changing where semantic valleys cut, the 800/20 limits, structural (adapter) boundaries, embeddings, or retrieval scoring.
- Anti-goal: retrieval getting worse. Packing changes segment boundaries of every long coherent block, so it is only done with a measured before/after check.

## Approaches

- **A. Pack whole sentences up to 800, then lines, then fixed windows (chosen).** Greedy: add sentences to the current segment until the next would
  exceed 800, then start a new one. A single sentence over 800 is split at line breaks the same way; a single line over 800 uses the existing
  700-character windows. Applies wherever the fixed-window fallback runs today (the no-valley case and an oversized semantic chunk).
- B. Balanced packing (equal-sized segments). Nicer sizes, more code, no clear retrieval gain; rejected as YAGNI.
- C. Lower the fixed window or add overlap. Still cuts mid-sentence; rejected.

## Design

`smos/ingest/segmenter.py`: new `_pack_spans(text) -> list[tuple[int, int]]` (contiguous, covering `text`): units = `_split_sentences(text)`;
greedily grouped up to `_MAX_SEGMENT_CHARS`; a unit longer than the limit is re-split on line breaks and grouped the same way; a line longer than
the limit goes through `_fixed_size_split`. `_build_span_tree` calls it in both places that call `_fixed_size_split` today. Text with no sentence or line
boundary (for example one long unpunctuated run) behaves exactly as before. Pre-existing documents change only when re-sent with changed text or
`?force=true`. No migration, no API change.

## Quality check (before this is accepted)

A script `docs/runbooks/scripts/segment_packing_check.py` builds a generated corpus (no real or company text): long coherent blocks with a known
"needle" sentence at a random position, plus lists and table-like blocks. It ingests the corpus twice into throwaway stores, once with the old fixed-window
fallback (patched in) and once with packing, and compares: share of segments that start and end on a sentence boundary, share of needle sentences left
whole, recall@5 of the needle's document for a query built from the needle, segment count and size distribution. Accept when sentence-intact
rates rise to about 100% and recall@5 does not drop. Results go in a verification record (figures from generated data only).

## Left to the builder

Names and constants (reuse `_MAX_SEGMENT_CHARS`), unit tests for the packer (sentences, lines, oversized unit, tiling, unicode), the corpus generator,
and the doc updates (known limits, parser guide "How blocks become segments").

## Designer's calls (check these)

1. Lines are a second fallback level, so tables and lists (rows, items) are not cut mid-row either.
2. Greedy packing. ~~Segments fill up to 800.~~ **Changed after the quality check:** the target is 700 (the old window size). Packing to 800 made segments about 14% larger and lowered recall@5 by about 0.03; 700 raised it by about 0.04 on the generated corpus (`docs/segment-packing-verification.md`). The 800 limit still decides whether a chunk needs cutting at all.
3. Existing documents are not re-cut automatically; use `?force=true`.
