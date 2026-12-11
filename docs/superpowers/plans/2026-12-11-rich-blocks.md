# Rich Blocks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a payload block carry a table grid, an equation, a figure reference, a clause path, a role and quality flags, and return them from the existing block and hit outputs.

**Architecture:** Additive optional fields on `ContentBlock`; migration 6 adds nullable columns to `document_blocks`; `save_blocks` takes dicts; `get_blocks` returns everything, `block_containing` (used by hits) returns the scalar fields only. No new endpoint, node type or edge type.

**Tech Stack:** Python, pydantic v2, SQLite, FastAPI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-rich-blocks-design.md`

## Global Constraints

- Schema version of the payload stays `"1.0"`; every new field is optional; old payloads validate unchanged.
- Migration 5 is never edited; the change is store migration 6 (`(6, "rich_block_columns", ...)`).
- `text` stays the verbatim, searchable string; offsets, segmentation, embeddings and `content_hash` depend only on `text`.
- `block_type` becomes `heading | paragraph | list | table | equation | figure`.
- `role` is one of `normative`, `example`, `note`, `informative`. `quality` is a list of non-empty strings.
- `figure` blocks always end up `derived = True`. SMOS never opens `source_ref`.
- Hits carry scalar fields only (`clause`, `heading_path`, `role`, `quality`, `derived`); the `table`/`equation`/`figure` object is returned only by `include=blocks`.
- Every hit key is always present; `null` means unknown (old document, no block).
- No company, standard or benchmark names in the repo (docs and tests use generic text).
- Use `python`/`pytest`, never `python3`. If a bare `pytest` collects nothing: `rtk proxy pytest tests/ -q`.

## Review Focus

- A `table` whose rows are ragged, or a `table` object on a `paragraph` block: quarantined with the block index in the message (Task 1).
- A `figure` with an empty description or no `source_ref.location`: quarantined (Task 1).
- Re-sending an identical document with richer fields (fast path `_refresh_unchanged`): details must still be refreshed, not kept stale (Task 2).
- A pre-0.6 document (no rich columns filled): hits and `include=blocks` return `null` for the new keys, no error (Task 2, Task 3).
- Unicode in `equation.source` and `figure.description` round-trips exactly through JSON columns (Task 2).

---

### Task 1: Contract models and validation

**Files:**
- Modify: `smos/ingest/contract.py` (`ContentBlock` at line 24, `validate_payload` at line 73)
- Test: `tests/test_rich_block_contract.py` (create)

**Interfaces:**
- Produces, in `smos/ingest/contract.py`:
  - `class SourceRef(BaseModel)`: `location: str`, `page: Optional[int] = None`, `region: Optional[list[float]] = None`.
  - `class TableDetail(BaseModel)`: `header_rows: int = 0`, `rows: list[list[str]]`.
  - `class EquationDetail(BaseModel)`: `format: Literal["latex", "mathml"]`, `source: str`.
  - `class FigureDetail(BaseModel)`: `source_ref: SourceRef`, `caption: Optional[str] = None`, `description: str`.
  - `ContentBlock` gains optional `clause: Optional[str]`, `heading_path: list[str]` (default empty), `role: Optional[Literal["normative","example","note","informative"]]`, `quality: list[str]` (default empty), `derived: bool = False`, `table: Optional[TableDetail]`, `equation: Optional[EquationDetail]`, `figure: Optional[FigureDetail]`; `block_type` Literal extended.
  - A `model_validator(mode="after")` on `ContentBlock` sets `derived = True` when `block_type == "figure"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_rich_block_contract.py`, using `_valid_payload`-style helper (copy the three-line helper from `tests/test_contract_validation.py`):
  - `test_old_payload_unchanged`: a plain paragraph payload has no errors and `blocks[0].derived is False`.
  - `test_figure_is_forced_derived`: `ContentBlock(block_type="figure", text="Figure 3 Limit curve. Shows load over time.", figure=FigureDetail(source_ref=SourceRef(location="doc://a", page=12), caption="Figure 3 Limit curve", description="Line chart, x time in h, y load in N."))` has `derived is True`.
  - `test_valid_table_equation_figure_have_no_errors`: one payload with a `table` block (`rows=[["Test","Limit"],["A","1"]]`, `header_rows=1`), an `equation` block (`format="latex"`, `source="E = m c^2"`), and the figure above, plus `clause="D.1"`, `heading_path=["D","D.1"]`, `role="normative"`, `quality=["formula_garbled"]` on one block: `validate_payload(...) == []`.
  - Rejections (each asserts the returned list contains one message that starts with `blocks[N]:` for the right N and mentions the field): ragged table rows; empty `table.rows`; `table` object on a `paragraph` block; `equation` object on a `table` block; `equation.source` blank; `figure` block without a `figure` object; `figure.description` blank; `figure.source_ref.location` blank; `page` below 1; `region` not 4 numbers; a `quality` entry that is blank; a `table` block whose `table` object is absent is allowed (plain table text keeps working).
  - `test_bad_role_rejected_by_model`: `ContentBlock(..., role="shouting")` raises `pydantic.ValidationError`.

- [ ] **Step 2: Run** `pytest tests/test_rich_block_contract.py -q`. Expected: FAIL (names not defined).

- [ ] **Step 3: Implement** the models above and the extra checks in `validate_payload`, as one `_validate_rich_fields(i, block) -> list[str]` helper called from the block loop. Messages follow the existing style, e.g. `blocks[2]: table rows must all have the same number of cells`.

- [ ] **Step 4: Run** `pytest tests/test_rich_block_contract.py tests/test_contract_validation.py tests/test_contract_schema.py -q`. Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add smos/ingest/contract.py tests/test_rich_block_contract.py
git commit -m "feat: rich block fields in the ingestion contract"
```

---

### Task 2: Migration 6, storage and ingest wiring

**Files:**
- Modify: `smos/storage/migrations.py` (after `_document_blocks`, register in `STORE_MIGRATIONS`)
- Modify: `smos/memory/vector_store.py:476-515` (`save_blocks`, `_block_row`, `get_blocks`, `block_containing`)
- Modify: `smos/tools/ingest_tools.py:87` and `:183` (both `save_blocks` calls)
- Modify: `tests/test_document_blocks.py:36-42` (column assertion)
- Test: `tests/test_rich_block_storage.py` (create)

**Interfaces:**
- Consumes: `ContentBlock` fields from Task 1.
- Produces:
  - Migration `(6, "rich_block_columns", _rich_block_columns)` adding nullable columns to `document_blocks`: `clause TEXT`, `heading_path TEXT` (JSON list), `role TEXT`, `quality TEXT` (JSON list), `derived INTEGER`, `details TEXT` (JSON object).
  - `VectorStore.save_blocks(doc_id: str, blocks: list[dict]) -> None`; each dict has `char_start`, `char_end`, `block_type` and optional `clause`, `heading_path`, `role`, `quality`, `derived`, `details`. Ordinal is the list index.
  - `VectorStore.get_blocks(doc_id) -> list[dict]`: keys `ordinal, char_start, char_end, block_type, clause, heading_path, role, quality, derived, details`. Old rows: `clause/role/details` = `None`, `heading_path`/`quality` = `None`, `derived` = `None`; new rows: `heading_path`/`quality` lists (possibly empty), `derived` bool, `details` dict or `None`.
  - `VectorStore.block_containing(doc_id, pos) -> Optional[dict]`: same keys except `details`.
  - `smos/tools/ingest_tools.py`: helper `_block_records(block_spans, blocks) -> list[dict]` shared by both call sites; `details` is the `model_dump(mode="json")` of whichever of `table`/`equation`/`figure` is set.

- [ ] **Step 1: Write the failing tests** in `tests/test_rich_block_storage.py` (store fixture and payload helper as in `tests/test_document_blocks.py`):
  - `test_migration_6_adds_columns`: run `STORE_MIGRATIONS[:5]` then all on `:memory:`; `PRAGMA table_info(document_blocks)` column names equal the five old ones plus `clause, heading_path, role, quality, derived, details`; existing rows keep their values and the new columns are `NULL`.
  - `test_rich_fields_round_trip`: ingest a payload with a table block, an equation block with `source="α ≤ β · γ"` and a figure block with a non-ASCII description; `get_blocks` returns the same `clause`, `heading_path`, `role`, `quality`, `derived` (`True` for the figure, `False` otherwise) and `details` dicts, equal to the input models' `model_dump(mode="json")`.
  - `test_block_containing_has_scalars_but_no_details`: result has `clause` and `derived` keys and no `details` key.
  - `test_resend_unchanged_text_refreshes_details`: ingest, then re-send the identical text with a changed `clause` and an added `role`; `segments_kept` is true in the result and `get_blocks` shows the new values.
  - `test_reingest_changed_text_replaces_details`: second ingest with different text and no rich fields leaves `get_blocks` rows with `clause is None` and `details is None`.
  - `test_old_row_reads_as_null`: insert a bare five-column row with raw SQL; `get_blocks` returns `None` for `clause`, `heading_path`, `role`, `quality`, `derived`, `details`.

- [ ] **Step 2: Run** `pytest tests/test_rich_block_storage.py -q`. Expected: FAIL.

- [ ] **Step 3: Implement** migration 6 (six `ALTER TABLE ... ADD COLUMN`), the new `save_blocks`/`_block_row`/`get_blocks`/`block_containing`, and `_block_records` in `ingest_tools.py`; replace both `save_blocks(...)` call sites. JSON columns use `json.dumps(..., ensure_ascii=False)`; `block_containing` selects every column except `details`.

- [ ] **Step 4: Update** `tests/test_document_blocks.py::test_migration_5_creates_table_on_existing_store`: run only `STORE_MIGRATIONS[:5]` for the column check (the five original columns), keep the `>= 5` version assertion. Rename the test `test_migration_5_creates_table`.

- [ ] **Step 5: Run** `pytest tests/test_rich_block_storage.py tests/test_document_blocks.py tests/test_resend_fast_path.py tests/test_backup_load.py tests/test_ingest_concurrency.py -q`. Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add smos/storage/migrations.py smos/memory/vector_store.py smos/tools/ingest_tools.py tests/test_rich_block_storage.py tests/test_document_blocks.py
git commit -m "feat: store rich block fields (migration 6)"
```

---

### Task 3: Hits and `include=blocks` output

**Files:**
- Modify: `smos/compression/context_builder.py:61-79` (`_BLOCK_KEYS`, `_enrich_metadata`)
- Modify: `smos/api/routes.py:176-184` (description of `include=blocks`)
- Test: `tests/test_rich_block_api.py` (create); extend pinned expectations in `tests/test_hit_enrichment.py:48-52`

**Interfaces:**
- Consumes: `VectorStore.block_containing` / `get_blocks` from Task 2.
- Produces: every segment hit's `metadata` always has `block_clause`, `block_heading_path`, `block_role`, `block_quality`, `block_derived` (null when unknown); `/nodes/{id}/text?include=blocks` blocks carry `clause, heading_path, role, quality, derived, details`.

- [ ] **Step 1: Write the failing tests** in `tests/test_rich_block_api.py` using the `api` fixture and the `_store`-style helpers from `tests/test_hit_enrichment.py`:
  - `test_post_rich_document_and_read_blocks`: POST a document (as JSON) with a table block (grid), an equation block and a figure block; GET `/api/v1/nodes/{doc_id}/text?include=blocks`; assert the three blocks carry the posted `details` (`table.rows`, `equation.source`, `figure.source_ref.location`), `figure` has `derived: true`, and joined `text[char_start:char_end]` equals the full text.
  - `test_hit_carries_scalar_rich_fields_but_not_details`: query for the figure's description words; the hit `metadata` has `block_type == "figure"`, `block_clause`, `block_derived is True`, and no `details` or `block_details` key.
  - `test_invalid_rich_payload_is_quarantined_over_http`: ragged table → response `status == "quarantined"` and the error text mentions `blocks[`.
  - `test_pre_rich_document_gives_null_keys`: ingest, then null the new columns with raw SQL on `app.state.store._db`; hits and `include=blocks` return `None` for all new keys without error.
  - In `tests/test_hit_enrichment.py` add the five new `block_*` keys to the two loops that assert unknown keys are present and `None`.

- [ ] **Step 2: Run** `pytest tests/test_rich_block_api.py tests/test_hit_enrichment.py -q`. Expected: FAIL.

- [ ] **Step 3: Implement** in `_enrich_metadata`: `meta["block_clause"]`, `["block_heading_path"]`, `["block_role"]`, `["block_quality"]`, `["block_derived"]` from `block` (null when `block` is None); extend `_BLOCK_KEYS`; update the route description text for `include=blocks`.

- [ ] **Step 4: Run** `pytest tests/test_rich_block_api.py tests/test_hit_enrichment.py tests/test_api_routes.py tests/test_api_scopes.py tests/test_api_auth.py -q`. Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add smos/compression/context_builder.py smos/api/routes.py tests/test_rich_block_api.py tests/test_hit_enrichment.py
git commit -m "feat: rich block fields on hits and include=blocks"
```

---

### Task 4: Documentation and parser brief

**Files:**
- Modify: `docs/guide/parser-author-guide.md` (block table at line 39, "Blocks are stored" at line 113; add a "Rich blocks" section with one example per type)
- Modify: `docs/guide/query-guide.md:133-134` (new `block_*` hit keys; `include=blocks` fields)
- Modify: `docs/API.md:97-111`
- Modify: `docs/guide/known-limits-and-roadmap.md` (documents ingested before 0.6 have no rich fields until re-sent; figures are never stored, only referenced; roadmap lines for Projects 2 and 3 of the review triage, `match_count` and cross-lingual retrieval parked)
- Create: `docs/guide/parser-brief-rich-blocks.md`
- Modify: `docs/guide/README.md` (link the brief)
- Test: existing `tests/test_docs_guide.py` (link and anchor guard)

**Interfaces:** none (documentation).

- [ ] **Step 1: Write** the brief as specified in the spec's "Documentation and parser brief": per construct what to emit (clause from the heading it sits under; table grid with `header_rows`, merged cells repeated, never one flattened line; equation as `latex` with plain-text fallback in `text` and `formula_garbled` when unsure; chart as `figure` with a description stating axes, units, series and the readable key values, and `source_ref` with `location` and `page`; `role` for normative/example/note). Generic failure patterns only (swapped operands, lost cells, missing last row), no company or standard names.
- [ ] **Step 2: Update** the other four docs, linking to the brief from `docs/guide/README.md`.
- [ ] **Step 3: Run** `pytest tests/test_docs_guide.py -q`. Expected: pass.
- [ ] **Step 4: Commit**

```bash
git add docs
git commit -m "docs: rich blocks in the guide, API summary and parser brief"
```

---

### Task 5: Verification against a real server and handoff

**Files:**
- Create: `docs/rich-blocks-verification.md`
- Modify: `docs/HANDOFF.md` (new session section, overwrite stale text per its own rules)
- Create: `docs/handoffs/2026-12-11-<hhmm>-rich-blocks-built.md` (via the `handoff` skill at session end)

- [ ] **Step 1: Run the full suite** `pytest tests/ -q` (fallback `rtk proxy pytest tests/ -q`). Expected: all pass; record the count.
- [ ] **Step 2: Start the real server** on a copy of a store (see `docs/runbooks/environment.md` and `docs/runbooks/scoped-retrieval.md` for how the earlier real-server checks were run), POST a document with all three rich types, read it back with `include=blocks`, query for the figure description, and confirm the migration upgrades a 0.5.0-format store in place with a backup file. Record each check and result in `docs/rich-blocks-verification.md`. Stop the server and any background process before ending the turn.
- [ ] **Step 3: Update** `docs/HANDOFF.md`: Project 1 of the review triage built; Projects 2 and 3 and the parked items; version not yet bumped or tagged.
- [ ] **Step 4: Commit**

```bash
git add docs
git commit -m "docs: rich blocks verification record and handoff"
```

---

## Self-review notes

- Spec coverage: contract fields and validation (Task 1); migration 6 and storage, including the fast re-send path and old rows (Task 2); hit scalar fields and `include=blocks` details (Task 3); parser guide, API, query guide, known limits and brief (Task 4); real-server check and handoff (Task 5). The spec's optional `has_details` hit boolean is left out on purpose (YAGNI: `block_type` already tells a client whether details exist).
- Names are consistent across tasks: `save_blocks(doc_id, list[dict])`, `get_blocks`, `block_containing`, `_block_records`, hit keys `block_clause` / `block_heading_path` / `block_role` / `block_quality` / `block_derived`.
- No release step: the version bump and tag stay a separate Governor decision.
