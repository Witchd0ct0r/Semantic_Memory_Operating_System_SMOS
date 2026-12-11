# Block References, Missing Documents and Obligations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a missing-documents report, a per-document obligations list, and parser-supplied block references that SMOS resolves and returns with the blocks.

**Architecture:** Two new read endpoints computed from stored data (graph placeholders; block text split into sentences), plus one optional contract field `refs`, stored in a new table (migration 7), resolved against the same document's block clauses at ingest, and returned by `read_blocks`.

**Tech Stack:** Python, pydantic v2, FastAPI, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-references-missing-documents-obligations-design.md`

## Global Constraints

- All new request fields and routes are optional/additive; existing responses are unchanged. Migration 7 is the only schema change; migrations 1 to 6 are not edited.
- Both new routes are read operations: add `("GET", "/api/v1/missing-documents")` and `("GET", "/api/v1/nodes/{node_id}/obligations")` to `READ_OPERATIONS` in `tests/test_api_scopes.py` in the task that adds each; name each in `docs/guide/*.md` (as `GET /api/v1/...`) in the same task because `tests/test_docs_guide.py` requires it.
- SMOS does not detect references in text and calls no model. Offsets are Unicode code points; `block_text[char_start:char_end] == sentence` for obligations.
- Reference matching is exact after normalising both clauses: case-folded, whitespace collapsed, one trailing period stripped. No fuzzy match.
- No company, standard or benchmark names in the repo. Use `python`; use `rtk proxy python -m pytest ...` for real pytest output. Write files that contain backslash escapes with the Write/Edit tools, not shell heredocs (escapes were turned into real newlines before).

## Review Focus

- A cited document that is ingested after the citing one stops being listed as missing; a placeholder with no incoming edge is not listed (Task 1).
- "e. g." and "z. B." inside an obligation sentence do not split it; an English and a German obligation in one block are both found; a heading or derived block containing "shall" is not (Task 2).
- Two blocks with the same clause give `ambiguous`; "5.2" does not resolve to "5.2.1"; a re-send with changed clauses replaces old reference rows; the unchanged-re-send path refreshes them (Task 3).
- A document ingested before migration 7 returns empty `refs` and `referenced_by`, no error (Task 3).

---

### Task 1: `GET /api/v1/missing-documents`

**Files:**
- Modify: `smos/memory/vector_store.py` (next to `list_documents`), `smos/api/routes.py`, `tests/test_api_scopes.py`
- Modify: `docs/guide/query-guide.md`, `docs/guide/agent-playbook.md`, `docs/API.md`
- Test: `tests/test_missing_documents.py` (create)

**Interfaces:**
- Produces: `VectorStore.list_missing_documents(tags: tuple[str, ...] = (), edge_type: str = "", limit: int = 100, offset: int = 0) -> tuple[int, list[dict]]`. A missing document is a graph node of type `document` whose metadata has `placeholder` true; its incoming edges (`store.graph.get_edges(id, "in")`) are the citations. Each citing edge becomes `{"doc_id", "doc_name", "edge_type", "clause"}` (`clause` from the edge metadata or `None`; `doc_name` from the citing node); entries are kept only when the citing node is a non-placeholder document carrying every tag in `tags` (its `domain_tags` plus `doctype:<type>`, as in `list_documents`) and, when `edge_type` is set, the edge type matches. A row is dropped when no entries remain. Row: `{"external_handle": {"system", "native_id"}, "name", "cite_count", "cited_by"}`; sorted by `cite_count` descending then `native_id`.
- Route: `GET /api/v1/missing-documents?tag=&edge_type=&limit=&offset=` (`tag` repeatable, `limit` 1..500 default 100, `offset` >= 0) returning `{"total", "documents"}`.

- [ ] **Step 1: Write failing tests** (`api` fixture, JSON over HTTP; post documents with `source_links`): document A (`domain_tags ["norm:A"]`) cites `X` with `cites` metadata `{"clause": "4.2"}` and `Y`; document B (`["norm:B"]`) cites `X`; response lists X with `cite_count` 2 first and Y with 1, `cited_by` carries `doc_id`, `doc_name`, `edge_type`, `clause`; `tag=norm:A` leaves X with one entry and Y; `tag=norm:B` leaves only X (count 1); `edge_type=verifies` returns nothing when only `cites` exist; after ingesting a document with `system`/`native_id` of X, X disappears; `limit=1&offset=1` pages with a stable total; a placeholder with no incoming edge is not listed (create one with `store.graph.add_node(..., metadata={"placeholder": True})`); read-only token succeeds, no token 401; the same native id in another system is a different row.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_missing_documents.py -q`. Expected: FAIL (404 route).
- [ ] **Step 3: Implement** the method (modelled on `list_documents`: read nodes under the lock, filter in Python) and the route; add the route to `READ_OPERATIONS`.
- [ ] **Step 4: Docs.** Query guide "Missing documents" section naming `GET /api/v1/missing-documents`, its parameters and row shape; playbook rule: "Before relying on a norm, check that it is ingested: `missing-documents` lists what was cited but never ingested"; `docs/API.md` row.
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_missing_documents.py tests/test_api_scopes.py tests/test_api_auth.py tests/test_docs_guide.py tests/test_discovery_api.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: GET /missing-documents`.

---

### Task 2: `GET /api/v1/nodes/{node_id}/obligations`

**Files:**
- Create: `smos/memory/obligations.py`
- Modify: `smos/api/routes.py`, `tests/test_api_scopes.py`, `docs/guide/query-guide.md`, `docs/guide/agent-playbook.md`, `docs/API.md`
- Test: `tests/test_obligations.py` (create)

**Interfaces:**
- Consumes: `read_blocks(store, doc_id, ordinals, with_text=True)` from `smos/memory/block_reader.py`; `_split_sentences` from `smos/ingest/segmenter.py`.
- Produces: `find_obligations(store: VectorStore, doc_id: str, roles: Optional[list[str]] = None, ordinals: Optional[list[int]] = None, limit: int = 500, offset: int = 0) -> Optional[dict]` returning `None` for a node that is not a document, else `{"doc_id", "document_hash", "complete", "total", "obligations": [...]}`; each obligation `{"ordinal", "clause", "heading_path", "role", "block_type", "sentence", "modal", "char_start", "char_end"}`. Blocks of type `heading` or `equation`, and `derived` blocks, are skipped. Phrases (case-insensitive, whole words; a module-level compiled pattern, longest alternative first): `shall`, `must`, `is to be`, `are to be`, `has to`, `have to`, `muss`, `müssen`, `soll`, `sollen`, `darf nicht`, `dürfen nicht`, `ist zu`, `sind zu`. `modal` is the first phrase matched, lower-cased. `roles` keeps only blocks whose role is in the list (blocks with no role excluded when it is given).
- Route: `GET /api/v1/nodes/{node_id}/obligations?role=&ordinals=&limit=&offset=` (`role` repeatable, `ordinals` comma-separated non-negative integers, `limit` 1..5000 default 500, `offset` >= 0); 404 for a non-document node; 400 for bad `ordinals`.

- [ ] **Step 1: Write failing tests** (`api` fixture): a document with a heading containing "shall", a normative paragraph "The load shall not exceed 5 N, e. g. under test A. The rig must be calibrated. Notes follow." (two obligations, the sentence containing "e. g." intact, `modal` `shall` and `must`, `block_text[char_start:char_end] == sentence`), an `example` role block with "shall", a German paragraph "Die Last darf 5 N nicht überschreiten. Der Prüfling muss kalibriert werden." (`darf nicht`, `muss`), a `derived` figure block whose description contains "shall" (skipped), a plain sentence without any phrase (not listed), the word "marshall" (not matched); `role=normative` keeps only blocks with that role; `ordinals=` restricts; `limit`/`offset` page with a stable `total`; clause, heading_path and role echo the block; 404 for an unknown node and for a section id; document with `delete_blocks` returns an empty list; 400 for `ordinals=a`; read-only token ok, no token 401.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_obligations.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `obligations.py` and the route; add to `READ_OPERATIONS`.
- [ ] **Step 4: Docs.** Query guide "Obligations" with the phrase lists, the fields and the loop-over-documents recipe; playbook: use it for coverage checks and still verify each sentence with `POST /api/v1/verify` before citing; `docs/API.md` row.
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_obligations.py tests/test_api_scopes.py tests/test_api_auth.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: GET /nodes/{id}/obligations`.

---

### Task 3: Block references

**Files:**
- Modify: `smos/ingest/contract.py` (`BlockRef`, `ContentBlock.refs`, validation, `_block_chars`), `smos/storage/migrations.py` (migration 7), `smos/memory/vector_store.py` (save/get/delete refs), `smos/tools/ingest_tools.py` (both `save_blocks` sites), `smos/memory/block_reader.py`
- Modify: `docs/guide/parser-author-guide.md`, `docs/guide/parser-brief-rich-blocks.md`, `docs/guide/query-guide.md`, `docs/API.md`, `docs/guide/known-limits-and-roadmap.md`
- Test: `tests/test_block_refs.py` (create); update `tests/test_rich_block_storage.py` only if its migration column assertion needs the new version

**Interfaces:**
- Produces: `BlockRef(BaseModel)` with `label: str`, `target_clause: str`; `ContentBlock.refs: list[BlockRef] = []`; `validate_payload` rejects a blank `label` or `target_clause` and more than 100 refs per block with `blocks[i]:` messages; `_block_chars` counts ref text.
- Produces: migration `(7, "block_refs", _block_refs)` creating `block_refs (id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT NOT NULL, ordinal INTEGER NOT NULL, seq INTEGER NOT NULL, label TEXT NOT NULL, target_clause TEXT NOT NULL, status TEXT NOT NULL, target_ordinal INTEGER)` with indexes on `(doc_id, ordinal)` and `(doc_id, target_ordinal)`.
- Produces: `resolve_refs(blocks: list[ContentBlock]) -> list[dict]` in `smos/ingest/contract.py` (pure): one dict `{"ordinal", "seq", "label", "target_clause", "status", "target_ordinal"}` per reference, one per candidate target when `ambiguous`; `status` in `resolved | unresolved | ambiguous`; the normalised key of both sides is case-folded, whitespace-collapsed, with one trailing `.` stripped; blocks without a clause never match.
- Produces: `VectorStore.save_block_refs(doc_id: str, refs: list[dict]) -> None` (replaces the document's rows; `save_blocks` and `delete_blocks` also clear them), `VectorStore.get_block_refs(doc_id: str) -> list[dict]`. Both ingest paths call `save_block_refs(doc_id, resolve_refs(payload.blocks))` right after `save_blocks`.
- Produces: `read_blocks` adds to every returned block `refs: [{"label", "target_clause", "status", "targets": [ordinals]}]` (grouped per `seq`) and `referenced_by: [{"ordinal", "label"}]` (rows whose `target_ordinal` equals the block's ordinal; for blocks of the selection only); both are `[]` when the document has no rows.

- [ ] **Step 1: Write failing tests** in `tests/test_block_refs.py`: contract (blank label, blank clause, 101 refs rejected with `blocks[i]:`; payload without refs unchanged; ref text counted in the size cap); `resolve_refs` (resolved by case and whitespace and trailing period: block clause `"5.2."` matches `"5.2"` and `" 5.2 "`; `"5.2"` does not match `"5.2.1"`; two blocks with clause `"D.1"` -> two `ambiguous` rows; unknown clause -> `unresolved` with `target_ordinal` `None`; blocks without a clause never match); migration (`STORE_MIGRATIONS[:6]` then all adds the table, version >= 7); store round trip and replacement on re-ingest with changed clauses; the unchanged-re-send path (identical text, changed `refs`) refreshes the rows (`segments_kept` true); API: POST a document with refs, `GET /api/v1/nodes/{id}/blocks?ordinals=...` shows `refs` with `targets` and `referenced_by` on the target block; `delete_blocks` then read returns empty lists; a block row created before migration 7 (no ref rows) returns empty lists.
- [ ] **Step 2: Run** `rtk proxy python -m pytest tests/test_block_refs.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** contract, migration, store methods, ingest wiring and `read_blocks` as specified.
- [ ] **Step 4: Docs.** Parser guide: `refs` in the rich-blocks table with the resolution rule and the three statuses; parser brief: send a reference for every "see 5.2" / "Annex E" the PDF contains, with the clause as printed; query guide: `refs` / `referenced_by` on block reads; known limits: references are within one document, exact clause match, older documents need a re-send; `docs/API.md` line.
- [ ] **Step 5: Run** `rtk proxy python -m pytest tests/test_block_refs.py tests/test_rich_block_contract.py tests/test_rich_block_storage.py tests/test_rich_block_api.py tests/test_block_reader.py tests/test_document_blocks.py tests/test_resend_fast_path.py tests/test_backup_load.py tests/test_docs_guide.py -q`. Expected: all pass.
- [ ] **Step 6: Commit** `feat: parser-supplied block references with resolution`.

---

### Task 4: Real-server verification and handoff

**Files:**
- Create: `docs/runbooks/scripts/e2e_refs_missing_obligations.py`, `docs/refs-missing-obligations-verification.md`, a handoff in `docs/handoffs/`
- Modify: `docs/HANDOFF.md`

- [ ] **Step 1: Full suite** `rtk proxy python -m pytest tests/ -q -p no:cacheprovider`. Expected: all pass; record the count.
- [ ] **Step 2: Real-server script** modelled on `docs/runbooks/scripts/e2e_retrieval_verify.py` (fresh store, port 18768, two tokens, server always stopped, no listener left): a document with clauses, references (resolved, unresolved, ambiguous) and obligations in English and German, citing two documents that are not ingested; check `refs` and `referenced_by` through `GET /nodes/{id}/blocks`, the obligations list (counts, modal, offsets that slice the block text exactly, role filter), `GET /missing-documents` before and after ingesting one of the cited documents, a re-send with changed refs, a read-only token, no token 401, and a store upgraded from the previous schema (seed with a store at version 6 by running migrations only up to 6, then open with the new code and check the backup file and the table). Record each result in the verification record.
- [ ] **Step 3: Update** `docs/HANDOFF.md` and write the session handoff (Project 3 done; remaining: parked `match_count` and cross-lingual retrieval; release decision; parser brief; `?force=true` re-cuts).
- [ ] **Step 4: Commit** `docs: references, missing documents and obligations verification record and handoff`.

---

## Self-review notes

- Spec coverage: missing-documents with tag, edge_type, paging and placeholder rules (Task 1); obligations with phrase lists, skipped block types, role/ordinals filters and offsets (Task 2); `refs` contract, migration 7, resolution rule, both ingest paths, `refs`/`referenced_by` on block reads (Task 3); real-server check and upgrade path (Task 4).
- Names are consistent: `list_missing_documents`, `find_obligations`, `resolve_refs`, `save_block_refs`, `get_block_refs`, `block_refs`.
