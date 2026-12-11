# Sentence Packing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the segmenter's fixed-window fallback with packing of whole sentences (then whole lines) up to 800 characters, and prove with a before/after check that retrieval does not get worse.

**Architecture:** One new function `_pack_spans` in `smos/ingest/segmenter.py` replaces both `_fixed_size_split` calls in `_build_span_tree`; `_fixed_size_split` stays as the last resort for a single line over the limit. A generated-corpus script compares old and new behaviour on throwaway stores.

**Tech Stack:** Python, sentence-transformers (bundled model), FAISS, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-sentence-packing-design.md`

## Global Constraints

- Segments are at most `_MAX_SEGMENT_CHARS` (800) characters unless a single line is longer; spans tile the text exactly (contiguous, first starts at 0, last ends at `len(text)`).
- Semantic-valley cuts, structural (adapter) boundaries, the 800/20 limits, embeddings, scoring and the API are untouched; no migration.
- Text with no sentence or line boundary behaves exactly as before (`_fixed_size_split`).
- The check corpus is generated; no real, company or standard text, and no figures from real data in the repo.
- `_build_span_tree` must call `_pack_spans` through the module global so the check script can patch it. Use `rtk proxy python -m pytest ...` to see real output; `python`, never `python3`.

## Review Focus

- A sentence longer than 800 characters with no line break in the middle of normal text: only that sentence is cut into windows, its neighbours stay whole (Task 1).
- A block that ends without a trailing newline or period, and text beginning with whitespace: spans still tile `[0, len(text))` (Task 1).
- Table-like text (pipe rows, no periods) and unpunctuated lists: cut at row boundaries, never mid-row unless a row exceeds 800 (Task 1).
- Retrieval: recall@5 for a needle sentence does not drop against the old fallback (Task 2).

---

### Task 1: `_pack_spans` and its use in `_build_span_tree`

**Files:**
- Modify: `smos/ingest/segmenter.py` (new function next to `_fixed_size_split`; the two `_fixed_size_split(...)` calls in `_build_span_tree`)
- Modify: `docs/guide/known-limits-and-roadmap.md` (sentence-splitting section), `docs/guide/parser-author-guide.md` ("How blocks become segments")
- Test: `tests/test_segmenter_packing.py` (create)

**Interfaces:**
- Produces: `_pack_spans(text: str) -> list[tuple[int, int]]` in `smos/ingest/segmenter.py`: contiguous spans covering `[0, len(text))`. Units are `_split_sentences(text)` spans (the first unit is extended to start at 0 and the last to end at `len(text)`, because `_split_sentences` drops whitespace-only spans); consecutive units are grouped while the group stays within `_MAX_SEGMENT_CHARS`; a unit longer than the limit is re-split on lines (`[^\n]*\n|[^\n]+$`) and grouped the same way; a line longer than the limit goes through `_fixed_size_split`. Text that fits returns `[(0, len(text))]`; empty text returns `[(0, 0)]` like `_fixed_size_split`.

- [ ] **Step 1: Write failing tests** in `tests/test_segmenter_packing.py` (import `_pack_spans`, `_fixed_size_split`, `_MAX_SEGMENT_CHARS`, `_build_span_tree`, `_flatten_leaves` from `smos.ingest.segmenter`; reuse a no-structure adapter like the one in `tests/test_segmenter_cascade.py`):
  - `test_coherent_text_is_cut_only_at_sentence_ends`: 40 distinct sentences of about 90 characters joined by single spaces (3,600 characters) -> every span has length <= 800, spans tile the text, every span but the last ends with `". "` boundary (`text[s:e].rstrip().endswith(".")`), every span but the first starts at an uppercase letter.
  - `test_packing_fills_up_to_the_limit`: the first span of that text is longer than 700 and at most 800 characters.
  - `test_oversized_sentence_is_cut_on_line_breaks`: 30 lines `"row N | a | b\n"` with no periods, total over 800 -> every span ends with `"\n"`, <= 800 characters, tiles.
  - `test_oversized_line_falls_back_to_fixed_windows`: `"x" * 2000` -> equals `_fixed_size_split("x" * 2000)`.
  - `test_only_the_oversized_sentence_is_windowed`: `"Short one. " + ("y" * 1000) + ". Short two."` -> first span starts at 0 and contains `"Short one. "` whole, the last span ends with `"Short two."`, tiles, and no span other than those covering the `y` run has length > 800.
  - `test_tiling_with_unicode_leading_and_trailing_whitespace`: German text with `ä`, `≤`, starting with `"  "` and ending with no newline: joined spans equal the text, first start 0, last end `len(text)`.
  - `test_short_text_is_one_span` and `test_empty_text`.
  - `test_tree_cuts_coherent_block_at_sentence_ends`: `_build_span_tree` of the 3,600-character text with the no-structure adapter -> every leaf <= 800 and each leaf's text stripped ends with `"."` except possibly the last.
  - End to end (store fixture as in `tests/test_resend_fast_path.py`): ingest that text as one paragraph block; every stored segment's `content` stripped ends with `"."`, begins with an uppercase letter, and the concatenation equals the text.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_segmenter_packing.py -q`. Expected: FAIL (`_pack_spans` missing).
- [ ] **Step 3: Implement** `_pack_spans` as specified and replace both `_fixed_size_split(child_text)` / `_fixed_size_split(span_text)` call sites in `_build_span_tree` with `_pack_spans(...)`.
- [ ] **Step 4: Docs.** Known limits: the fixed-window fallback now packs whole sentences, then lines; only a single line over 800 characters is cut inside; applies to new or changed documents, `?force=true` re-cuts. Parser guide: one sentence in "How blocks become segments" saying a long block is cut at sentence ends, then line ends (write one row or list item per line).
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_segmenter_packing.py tests/test_segmenter_cascade.py tests/test_segmenter_containment.py tests/test_segmenter_abbreviations.py tests/test_document_blocks.py tests/test_resend_fast_path.py tests/test_force_resegment.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: pack whole sentences and lines instead of fixed windows`.

---

### Task 2: Before/after quality check, full suite, handoff

**Files:**
- Create: `docs/runbooks/scripts/segment_packing_check.py`, `docs/segment-packing-verification.md`
- Modify: `docs/HANDOFF.md`, a handoff in `docs/handoffs/`

- [ ] **Step 1: Write the check script** (`SP` env var for scratch, fixed random seed, bundled embedding model, no network). Generate 40 documents, each with one coherent paragraph block of about 3,000 characters (about 30 distinct filler sentences from one topical template pool with random parameters, so there is no topic change) containing one unique "needle" sentence at a random position (a unique pseudo-word code plus a number); also 10 table-like blocks (pipe rows, no periods) and 10 list blocks (items per line, no periods). For each mode, `old` (patch `segmenter._pack_spans` to `lambda t: _fixed_size_split(t)`) and `new` (unpatched), ingest the whole corpus into a throwaway `VectorStore` and measure: (a) share of segments in the coherent blocks that start and end on a sentence boundary; (b) share of table/list segments that start and end on a line boundary; (c) share of needles that lie whole inside one segment; (d) recall@5: for each needle a query built from its code and number words, `semantic_query(query, 5, store)`, success when a returned segment of that document contains the whole needle; (e) segment count and the median and maximum segment length. Print a table and exit non-zero unless the new sentence-intact and line-intact shares are 100% on the generated data and new recall@5 >= old recall@5 minus 0.02.
- [ ] **Step 2: Run it** `SP=<scratch> python docs/runbooks/scripts/segment_packing_check.py`. Expected: exit 0 and the table printed. If recall@5 drops or an intact share is below 100%, stop and report; do not weaken the thresholds.
- [ ] **Step 3: Full suite** `rtk proxy python -m pytest tests/ -q -p no:cacheprovider`. Expected: all pass; record the count.
- [ ] **Step 4: Record** the table (generated data only) and the full-suite count in `docs/segment-packing-verification.md`; update `docs/HANDOFF.md` (the open finding is resolved; `force` re-cuts existing documents; next is Project 3) and write the handoff.
- [ ] **Step 5: Commit** `docs: sentence packing verification record and handoff`.

---

## Self-review notes

- Spec coverage: packer with sentence then line then fixed fallback (Task 1); both call sites replaced (Task 1); docs (Task 1); quality check with the named metrics and acceptance rule (Task 2); no migration, existing documents re-cut only by `force` (stated in docs).
- The patch point `segmenter._pack_spans` is named in the Global Constraints and used in Task 2.
