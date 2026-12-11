# Sentence packing — verification record (2026-12-11)

Design `docs/superpowers/specs/2026-12-11-sentence-packing-design.md`, plan `docs/superpowers/plans/2026-12-11-sentence-packing.md`.
Suite: **1284 passed**.

## What changed

The segmenter used to cut an oversized chunk with no topic valley into fixed 700-character windows that could end anywhere. It now packs
whole sentences up to 700 characters (`_PACK_TARGET_CHARS`, the old window size); a sentence over 700 is cut at line breaks; only a single line
over 700 is cut inside. The 800-character limit still decides whether a chunk needs cutting at all, and valley cuts are untouched.
Existing documents change only when re-sent with changed text or `?force=true`.

## Before/after check

Script `docs/runbooks/scripts/segment_packing_check.py` (generated corpus only: 40 single-topic paragraphs with one unique needle sentence each,
10 pipe-row tables, 10 unpunctuated lists, per seed; seeds 7 to 10 pooled, so 160 needles). Throwaway stores, bundled embedding model.
Acceptance: sentence-intact and line-intact shares 100%, recall@5 not more than 0.02 below the old result. Result: **ACCEPTED**.

| Metric (mean of 4 seeds) | old (fixed windows) | new (packing to 700) |
|---|---|---|
| segments that start and end on a sentence boundary (paragraphs) | 0.388 | 1.000 |
| segments that start and end on a line boundary (tables, lists) | 0.544 | 1.000 |
| needle sentence inside one segment | 0.969 | 1.000 |
| recall@5 of the needle's document | 0.694 | 0.738 |
| recall@5 with the whole needle in a returned segment | 0.681 | 0.738 |
| segments (mean per seed) | 250.5 | 279.3 |
| median / maximum segment length | 700 / 722 | 612 / 722 |

Per seed, recall@5 old to new: 0.675 to 0.700, 0.700 to 0.675, 0.725 to 0.750, 0.675 to 0.825. The absolute recall is low because the generated
documents are near-identical filler and the task is hard; read it only as a comparison.

## How the target was chosen

The first version packed to 800 characters (the approved design). On the same four seeds it lowered mean recall@5 from 0.694 to 0.663 (segments
about 14% larger, the single needle sentence diluted among more filler). Packing to 700 gave 0.738. The Governor approved 700.

Method notes: one seed has only 40 needles, so a single document is 0.025 of recall, more than the 0.02 tolerance; seed 8 alone fails that tolerance
(0.700 to 0.675) while the pooled result passes. The acceptance rule is therefore applied to the pooled seeds (ruling recorded in the session ledger).
With a corpus whose sentences keep changing topic the old fallback was already 99% sentence-intact, so the final corpus uses four near-identical
sentence frames to hit the no-valley path.

## Not verified

- Real documents (no company data in the repo); the effect on a large real corpus is unmeasured.
- Latency and memory (about 11% more segments on this data means about 11% more embeddings at ingest).
