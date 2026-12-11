# Retrieval Fixes, Block Reads and Verify Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix mid-sentence segment cuts, add result-shaping options to `/query` and `/recall`, add a block-read endpoint (also the table of contents) and a quote-verification endpoint.

**Architecture:** One shared reader (`smos/memory/block_reader.py`) rebuilds a document's text from its segments and slices it by the stored block offsets; the block route, `block_text` on hits and `verify` all use it. Query options are post-filters inside `build_context` that run before `offset`/`k` slicing. No migration, no new storage.

**Tech Stack:** Python, pydantic v2, FastAPI, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-retrieval-fixes-and-verify-design.md`

## Global Constraints

- Every new request field is optional and its default reproduces today's response; new response keys are additive only.
- No migration, no model call, no change to ranking, `score`, `total` or paging semantics.
- Both new routes are read operations behind `require_token`: add `("GET", "/api/v1/nodes/{node_id}/blocks")` and `("POST", "/api/v1/verify")` to `READ_OPERATIONS` in `tests/test_api_scopes.py` in the task that adds each route.
- `tests/test_docs_guide.py` requires every endpoint to be named in `docs/guide/*.md` (as `GET /api/v1/...`): the task that adds a route also documents it.
- `verify` normalises whitespace only (`\s+` collapsed to one space); no Unicode compatibility folding, ever.
- Offsets are Unicode code points. Docs say "rich blocks"-style wording, never a version number.
- No company, standard or benchmark names in the repo. Use `python`/`pytest`; to see real pytest output use `rtk proxy python -m pytest ...`.

## Review Focus

- A quote that differs from the block only by a garbled or compatibility-equivalent glyph must be `not_found`, never matched (Task 5).
- `verify` on a `derived` block whose text contains the quote returns `derived`, not `exact` (Task 5).
- `dedupe_blocks` with paging: page 2 never repeats a block shown on page 1, and a page is full when enough distinct blocks exist (Task 3).
- A document with no stored blocks (pre-0.5.0) or an incomplete document: block read returns `blocks: []` / `complete: false`, `verify` returns `unknown_block`, no 500 (Tasks 2, 5).
- `force=true` on an unchanged document rebuilds segments (new ids, `segments_kept: false`) and never leaves duplicate segments (Task 1).

---

### Task 1: Abbreviation-aware sentence split and `force`

**Files:**
- Modify: `smos/ingest/segmenter.py:23-47` (`_SENTENCE_BOUNDARY_RE`, `_split_sentences`)
- Modify: `smos/tools/ingest_tools.py` (`do_ingest_document_schema`, `_ingest_locked`)
- Modify: `smos/api/routes.py:216-219` (`post_document`)
- Modify: `docs/guide/parser-author-guide.md` (re-ingesting section), `docs/guide/known-limits-and-roadmap.md`, `docs/API.md`
- Test: `tests/test_segmenter_abbreviations.py` (create), `tests/test_force_resegment.py` (create)

**Interfaces:**
- Produces: `_split_sentences(text: str) -> list[tuple[int, int]]` (same signature, new behaviour); `do_ingest_document_schema(payload, store, adapter=None, *, force: bool = False) -> dict`; `POST /api/v1/documents?force=true`.

- [ ] **Step 1: Write failing tests.** `tests/test_segmenter_abbreviations.py`, each asserting the number of spans and the text of the first span from `_split_sentences`: `"Use a fixture, e. g. a clamp. Next sentence follows."` -> 2 spans, first ends with `"clamp. "`; `"Verwenden Sie z. B. eine Klemme. Danach folgt der Test."` -> 2; `"That is, i. e. the load. Done."` -> 2; `"Torque of approx. 5 Nm applies. Next."` -> 2; `"See Annex A. The next sentence."` -> 2 spans (still splits); `"First sentence. Second sentence."` -> 2; `"Is it so? Yes! Fine."` -> 3; existing `tests/test_segmenter_cascade.py` split tests still pass. `tests/test_force_resegment.py` (store fixture as in `tests/test_resend_fast_path.py`): ingest a document; re-send identical with `force=True` -> result `segments_kept` is `False`, segment ids differ from the first ingest, `store.get_segment_ids_by_doc(doc_id)` has no duplicates and its length equals `segment_count`; re-send identical without force -> `segments_kept` is `True` and ids unchanged; over HTTP (`api` fixture) `POST /api/v1/documents?force=true` returns `segments_kept` false.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_segmenter_abbreviations.py tests/test_force_resegment.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `_split_sentences`, keep the regex to find candidate boundaries, then drop a boundary when the whitespace-delimited token ending at the period, lowercased and stripped of trailing periods, is in a module constant `_ABBREVIATIONS` (frozenset: `e.g, i.e, z.b, d.h, u.a, approx, cf, vs, fig, tab, nr, bzw, ca, usw, vgl, abs, bspw, sog, ggf, inkl, evtl`; not `etc`, not `no`), or when it is a single letter and the next token is a lowercase word or another single letter plus period. `force` skips `_is_unchanged_resend` in `_ingest_locked`; the existing complete-checkpoint path then deletes and rebuilds the segments. `post_document` takes `force: bool = False` as a query parameter and passes it on.
- [ ] **Step 4: Docs.** Parser guide re-ingest section: `force=true` re-cuts an unchanged document with the current segmenter, ids change, segment summaries and links are dropped (same as a changed text), send `summary` again. Known limits: the abbreviation guard applies to new or changed documents; use `force` to re-cut. `docs/API.md`: the parameter.
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_segmenter_abbreviations.py tests/test_force_resegment.py tests/test_segmenter_cascade.py tests/test_segmenter_containment.py tests/test_resend_fast_path.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: abbreviation-aware sentence split and force re-segmentation`.

---

### Task 2: Block reader and `GET /nodes/{node_id}/blocks`

**Files:**
- Create: `smos/memory/block_reader.py`
- Modify: `smos/api/routes.py` (new route after `get_node_text`)
- Modify: `tests/test_api_scopes.py` (READ_OPERATIONS), `docs/guide/query-guide.md`, `docs/API.md`
- Test: `tests/test_block_reader.py` (create)

**Interfaces:**
- Produces: `read_blocks(store: VectorStore, doc_id: str, ordinals: Optional[list[int]] = None, with_text: bool = True) -> Optional[dict]`: returns `None` when `doc_id` is not a `document` node; otherwise `{"doc_id", "document_hash", "char_length", "complete", "blocks": [...], "missing": [ordinals asked for but not stored]}`. Each block: `ordinal, char_start, char_end, length, block_type, clause, heading_path, role, quality, derived, details` and `text` when `with_text`. `ordinals=None` means every block. Text comes from `reconstruct(store, doc_id)` sliced by `[char_start:char_end]`; reconstruct is called once per call.
- Route: `GET /api/v1/nodes/{node_id}/blocks?ordinals=3,4,9` or `?around=5&radius=2` (radius 0..10, default 1) and `text=true|false` (default true). Rules: `ordinals` and `around` together -> 400; `text=true` with no selector -> 400; more than 200 ordinals, or a selector resolving to more than 200 blocks with text -> 400 (the cap does not apply to `text=false` listings); non-integer ordinals -> 400; not a document -> 404.

- [ ] **Step 1: Write failing tests** in `tests/test_block_reader.py` using the `api` fixture and a document with four blocks (heading, paragraph, table with grid, figure): `read_blocks` with ordinals `[1, 3]` returns those two blocks, `text` equals the exact source slice for each (use unicode text with `ä` and `≤`), figure `derived` true; `with_text=False` and `ordinals=None` lists all four with `length == char_end - char_start` and no `text` key; unknown ordinal 9 appears in `missing`; unknown doc id returns `None`; a document whose blocks were deleted (`store.delete_blocks`) returns `blocks == []`. HTTP: `ordinals=1,3`, `around=2&radius=1` (ordinals 1..3), `text=false` toc, and the 400/404 cases above; the response contains `document_hash` equal to the one from `GET /documents`.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_block_reader.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `smos/memory/block_reader.py` and the route (description names the selectors and the 200 cap). Add the route to `READ_OPERATIONS`.
- [ ] **Step 4: Docs.** `docs/guide/query-guide.md`: a section "Reading blocks" naming `GET /api/v1/nodes/{node_id}/blocks` with the three selector forms and the toc use; `docs/API.md` line.
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_block_reader.py tests/test_api_scopes.py tests/test_api_auth.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: block reader and GET /nodes/{id}/blocks`.

---

### Task 3: Query options (`dedupe_blocks`, `segments_only`, `compact`, `block_text`)

**Files:**
- Modify: `smos/api/models.py` (`QueryIn`, `RecallIn`), `smos/api/routes.py` (`post_query`, `post_recall`), `smos/tools/semantic_tools.py` (`semantic_query`), `smos/memory/recall_engine.py` (`recall`), `smos/compression/context_builder.py` (`build_context`, `to_retrieved_context`)
- Modify: `docs/guide/query-guide.md`, `docs/API.md`
- Test: `tests/test_query_options.py` (create)

**Interfaces:**
- Consumes: `read_blocks` from Task 2.
- Produces: keyword-only `dedupe_blocks: bool = False, segments_only: bool = False, compact: bool = False, block_text: bool = False` on `build_context`, `semantic_query` and `recall` (the last for strategies `hybrid` and `repo`; other strategies ignore them); the same four optional booleans on `QueryIn` and `RecallIn`.
- Behaviour: `segments_only` keeps records whose `metadata.doc_id` is set; `dedupe_blocks` keeps the best-ranked record per `(doc_id, block ordinal)` (found with `store.block_containing(doc_id, metadata.char_start)`; records without a block are kept). Both run on the sorted candidate list before the `offset`/`k` slice and before graph expansion, and when either is on the merged candidate pool is widened (`top_k` of `_rrf_merge` times 5) so a page is full when enough distinct blocks exist. `compact` sets `section_summary`, `section_summary_source`, `document_summary`, `document_summary_source`, `summary_source` to `None` and deletes the metadata keys `tier`, `timestamp`, `source_ids` when present. `block_text` adds `metadata["block_text"]` (the exact block text, `None` when the block is unknown), reading each distinct document once through `read_blocks`. `total`, `score`, `rank` untouched.

- [ ] **Step 1: Write failing tests** in `tests/test_query_options.py` (`api` fixture, JSON over HTTP): (a) four documents each with one block of about 2,000 characters that repeats a distinctive sentence (so each splits into several segments of one block); `k=4` without options returns several hits with the same `(doc_id, block_ordinal)`; with `dedupe_blocks` it returns four hits with distinct pairs; pages `offset=0,k=2` and `offset=2,k=2` with `dedupe_blocks` share no pair. (b) A plain note stored via `POST /api/v1/memories` that matches the query appears by default and is absent with `segments_only`; `total` is identical in both responses. (c) `compact`: every hit has `document_summary is None` and no `tier`/`timestamp`/`source_ids` metadata keys while `summary`, `rank`, `score` and `block_*` keys are present; without it the document summary is present (ingest with `summary`). (d) `block_text`: a hit's `metadata["block_text"]` equals the source text of its block (more than the segment `content` for the long block); a plain note's is `None`. (e) Defaults: a response with no options equals the response with all four set to false. (f) `/recall` hybrid honours `dedupe_blocks` and `compact`.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_query_options.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** as described; field descriptions in the models name each option.
- [ ] **Step 4: Docs.** Query guide: a table of the four options with an example; `docs/API.md` line; note that `total` is unchanged by `segments_only`.
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_query_options.py tests/test_hit_enrichment.py tests/test_hybrid_retrieval.py tests/test_recall_engine.py tests/test_retrieval_summaries.py tests/test_discovery_api.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: dedupe_blocks, segments_only, compact and block_text on query and recall`.

---

### Task 4: `dedupe_blocks` on `/requirement-context`

**Files:**
- Modify: `smos/api/models.py` (`RequirementContextIn`), `smos/api/routes.py` (`post_requirement_context`), `smos/memory/requirement_context.py` (`requirement_context`, `_normative_items`)
- Modify: `docs/guide/query-guide.md`
- Test: `tests/test_requirement_context_dedupe.py` (create)

**Interfaces:**
- Produces: `requirement_context(..., dedupe_blocks: bool = False)`; `RequirementContextIn.dedupe_blocks: bool = False`. In `_normative_items` a `seen_blocks` set keyed `(doc_id, block ordinal)`, filled from `store.block_containing(doc_id, record["metadata"]["char_start"])`; an item whose key is already seen is skipped; items without a block are kept. Applies to cited and semantic-match items alike, before the `k_per_section` slice.

- [ ] **Step 1: Write failing test:** a standard document (`doc_type="standard"`) with one long block that splits into several segments matching a draft text; `POST /api/v1/requirement-context` with `{"text": ..., "k_per_section": 5}` returns more than one normative item from the same block; with `"dedupe_blocks": true` exactly one per block, and a second standard document's block still appears. Default response unchanged when the flag is false.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_requirement_context_dedupe.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** as above; document the flag (normative section only).
- [ ] **Step 4: Run** `rtk proxy python -m pytest tests/test_requirement_context_dedupe.py tests/test_requirement_context.py tests/test_requirement_context_e2e.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat: dedupe_blocks on requirement-context normative items`.

---

### Task 5: `POST /verify`

**Files:**
- Create: `smos/memory/verify.py`
- Modify: `smos/api/models.py` (`VerifyCheck`, `VerifyIn`), `smos/api/routes.py` (route, read router), `tests/test_api_scopes.py`
- Modify: `docs/guide/query-guide.md`, `docs/guide/agent-playbook.md`, `docs/API.md`
- Test: `tests/test_verify.py` (create)

**Interfaces:**
- Consumes: `read_blocks` from Task 2.
- Produces: `verify_quotes(store: VectorStore, checks: list[dict]) -> list[dict]` in input order; each result echoes `doc_id`, `ordinal`, `document_hash` (or `None`) and has `status` in `exact | whitespace_normalized | not_found | derived | unknown_block`; `exact` and `whitespace_normalized` add `char_start`, `char_end` (offsets inside the block text, end exclusive; for normalized they index the original block text); `unknown_block` adds `reason` (`unknown document`, `no stored blocks`, `unknown ordinal`, `incomplete document`). Models: `VerifyCheck{doc_id: str, ordinal: int >= 0, quote: str}` (quote must contain a non-whitespace character), `VerifyIn{checks: list[VerifyCheck]}` with 1..200 items; route `POST /api/v1/verify`, response `{"results": [...]}`.
- Algorithm: group checks by `doc_id`, call `read_blocks` once per document with the wanted ordinals; `derived` block -> `derived` (checked first); try `block_text.find(quote)`; else collapse `\s+` to a single space in block and quote (quote stripped), keep an index map from normalised to original positions, find, map the range back; else `not_found`. First occurrence only.

- [ ] **Step 1: Write failing tests** in `tests/test_verify.py` (`api` fixture): document with a normative paragraph containing `ä`, `≤` and a line break inside a sentence, an equation block with text `α ≤ β`, and a figure block: exact quote -> `exact` and `block_text[char_start:char_end] == quote` (read via the blocks route); the same quote with the line break replaced by a space -> `whitespace_normalized`, with the original-text range covering the line break; a quote with a changed word -> `not_found`; quote `𝛼 ≤ 𝛽` (mathematical italic) against `α ≤ β` -> `not_found` (no folding); a quote taken from the figure description -> `derived`; unknown ordinal, unknown `doc_id`, and a document after `store.delete_blocks` -> `unknown_block` with the right `reason`; 201 checks -> 422; empty `checks` -> 422; quote of only spaces -> 422; results come back in input order across two documents; a read-only token can call it, no token gets 401.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_verify.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `verify.py`, models and route (description lists the five statuses); add `("POST", "/api/v1/verify")` to `READ_OPERATIONS`.
- [ ] **Step 4: Docs.** Query guide: "Verifying quotes" with the status table and the rule that `whitespace_normalized` is reported, never silently accepted as exact; agent playbook: verify every quote before citing it, and never cite a `derived` block as the norm's wording; `docs/API.md` line.
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_verify.py tests/test_api_scopes.py tests/test_api_auth.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: POST /verify`.

---

### Task 6: Real-server verification and handoff

**Files:**
- Create: `docs/runbooks/scripts/e2e_retrieval_verify.py`, `docs/retrieval-verify-verification.md`, a handoff in `docs/handoffs/`
- Modify: `docs/HANDOFF.md`

- [ ] **Step 1: Run the full suite** `rtk proxy python -m pytest tests/ -q -p no:cacheprovider`. Expected: all pass; record the count.
- [ ] **Step 2: Write and run the real-server script** modelled on `docs/runbooks/scripts/e2e_rich_blocks.py` (scratch folder outside the repo, port 18767, server always stopped, check no listener remains): ingest a document with "e. g." / "z. B." text and check no segment ends on them; re-send with `force=true` and check `segments_kept` false; `GET /nodes/{id}/blocks` with `ordinals`, `around` and `text=false`; `/query` with each option and the defaults unchanged; `/verify` with exact, normalised, not-found, derived and unknown-block cases, including the mathematical-italic quote; a read-only token succeeds and no token gets 401. Record each check and result in `docs/retrieval-verify-verification.md`.
- [ ] **Step 3: Update** `docs/HANDOFF.md` (new section, overwrite stale text) and write the session handoff; state that Project 3 and the parked items remain, and that nothing is tagged.
- [ ] **Step 4: Commit** `docs: retrieval fixes and verify verification record and handoff`.

---

## Self-review notes

- Spec coverage: segmenter guard and `force` (Task 1); `block_reader`, block route and toc (Task 2); `dedupe_blocks`, `segments_only`, `compact`, `block_text` on query and recall (Task 3); `dedupe_blocks` on requirement-context (Task 4); `verify` with all five statuses (Task 5); real-server check and handoff (Task 6). Pinned scope lists and the docs guard are updated in the task that adds each route.
- Interpretations of the spec, for the ledger: `compact` sets the repeated summary fields to `null` (keys stay, so the response shape is stable) and deletes only the three bookkeeping metadata keys; `block_text` lives in `metadata`; the 200-block cap applies to text reads, not to `text=false` listings (a table of contents for a long document must not be refused).
- Names are consistent: `read_blocks`, `verify_quotes`, `_ABBREVIATIONS`, `dedupe_blocks`, `segments_only`, `compact`, `block_text`, `force`.
