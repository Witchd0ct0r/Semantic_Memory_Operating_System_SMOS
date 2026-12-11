# SMOS — Current State & Handoff

**Update this file at the end of every session** (what shipped, what's next) so a fresh
session can orient from this file alone. Overwrite stale sections rather than appending a
history log; git history is the log.

---

## Where things stand (2026-11-04, session 12)

> **Session 12 built and PUBLISHED release v0.5.0 (2026-11-04, tag on eeeb823, pushed; Debian update and block backfill pending on the Governor).**
> Trigger: an external parser + query-agent pipeline sent an issue ledger (SMOS-001..012). Done: **tag scoping is a real pre-filter**
> (the only behaviour change: `tags` used to leak, see `docs/scoped-retrieval-verification.md` section 1), `tags_all`/`tags_none`/`offset`,
> `total` and `unknown_tags` on `/query` and `/recall`, always-numeric `score`, `GET /documents`, `GET /tags`, store migrations 4
> (`memory_tags`, backfilled) and 5 (`document_blocks`), every hit carries `document_hash` and its parser block (`block_*`),
> `/nodes/{id}/text` returns `document_hash`, `char_length` and `?include=blocks`, and an identical re-send keeps segment ids
> (`segments_kept`). Design `docs/superpowers/specs/2026-11-04-scoped-retrieval-and-discovery-design.md`, plan
> `...plans/2026-11-04-scoped-retrieval-and-discovery.md`, record `docs/scoped-retrieval-verification.md` (real server on a 0.4.0 store:
> 28/28), runbook `docs/runbooks/scoped-retrieval.md` (includes release notes). **Next:** on Debian time the migration
> on a copy of the store, update, re-send documents (with `summary`!) to backfill blocks, and let the tool-user agent re-check
> alignment with its read-only token. Parked from the ledger: multilingual embeddings (SMOS-005, needs evidence), document delete and
> stable ids (006), batch query (010), Retry-After / quarantine status (007), a `group` key for multi-block clauses.

> **RELEASED as v0.6.0 (2026-12-12; tag on 072c997, pushed; GitHub Release published, not draft; notes in `docs/runbooks/release-0.6.0.md`).** It contains session 13 (SYS.2),
> rich blocks, retrieval fixes and verify, sentence packing and session 16. No image rebuild needed, migrations 6 and 7 run at startup. **Still to do by the Governor:** update
> Debian from the dashboard (back up first), then re-send documents (`?force=true` to re-cut; send `summary` and links again).

## Session 16 (2026-12-11): references, missing documents and obligations (released in v0.6.0)

> Project 3 of the tool-review triage, so the triage is finished apart from the parked items. Built: `GET /missing-documents` (cited but never ingested, with
> who cites them; `tag`, `edge_type`, paged); `GET /nodes/{id}/obligations` (shall/must/muss/soll... sentences with block, clause, role and exact offsets;
> computed at request time; `role`, `ordinals`, paged); block `refs` (parser-supplied `label` + `target_clause`), store migration 7 (`block_refs`), exact clause
> resolution inside one document (`resolved` / `ambiguous` / `unresolved`), `refs` and `referenced_by` on `GET /nodes/{id}/blocks`. SMOS still does not detect
> references in text. Design `docs/superpowers/specs/2026-12-11-references-missing-documents-obligations-design.md`, plan
> `...plans/2026-12-11-references-missing-documents-obligations.md`, record `docs/refs-missing-obligations-verification.md` (1307 tests; real server 22/22 incl.
> the 6 to 7 upgrade). **Next:** the Governor decides the release (rich blocks, retrieval fixes/verify, sentence packing, this, and session 13's SYS.2 work are all
> unreleased); `?force=true` re-sends to re-cut old documents; the parser brief goes to the parser work. Parked: `match_count`, cross-lingual retrieval.

## Session 15 (2026-12-11): retrieval fixes, block reads and verify built on `main`, NOT yet tagged

> Project 2 of the tool-review triage. Built: abbreviation-aware sentence split (English/German list) and `POST /documents?force=true` (re-cut an
> unchanged document; ids change, segment summaries and links dropped); `GET /nodes/{id}/blocks` (`ordinals` / `around`+`radius`, `text=false` is the
> table of contents; shared reader `smos/memory/block_reader.py`); `dedupe_blocks`, `segments_only`, `compact`, `block_text` on `/query` and `/recall`
> (hybrid/repo), `dedupe_blocks` on `/requirement-context`; `POST /verify` (`exact` / `whitespace_normalized` / `not_found` / `derived` / `unknown_block`,
> whitespace-only normalisation, no Unicode folding). Design `docs/superpowers/specs/2026-12-11-retrieval-fixes-and-verify-design.md`, plan
> `...plans/2026-12-11-retrieval-fixes-and-verify.md`, record `docs/retrieval-verify-verification.md` (1275 tests; real server 19/19).
> **Finding resolved the same day:** coherent long blocks had no similarity valley, so the segmenter fell back to fixed 700-character windows that cut
> mid-sentence (the main source of review item P-5). Now packs whole sentences up to 700 characters (then lines, then fixed windows); before/after on a
> generated corpus: sentence-intact 39% to 100%, row-intact 54% to 100%, recall@5 0.694 to 0.738 (`docs/segment-packing-verification.md`; packing to 800 had
> lowered recall, so 700). Existing documents need `?force=true` to be re-cut. **Next:** Project 3 (intra-document reference
> edges, missing-norms report, obligation index). Parked: `match_count`, cross-lingual retrieval. Version still 0.5.0; release is the Governor's call.

## Session 14 (2026-12-11): rich blocks built on `main`, NOT yet tagged

> Trigger: a tool review from a lifetime-elicitation run (23 requirements from one standard): verbatim retrieval held, but formulas arrived
> garbled, tables flattened, no block had a clause number, and charts could not be represented. Triage: three projects. **Project 1 is built:**
> a block may carry `clause`, `heading_path`, `role`, `quality`, `derived`, and `table` (cell grid), `equation` (latex/mathml) or `figure`
> (`source_ref` pointer, caption, parser-written description; SMOS stores no image, figures are always `derived`). Store migration 6 adds
> nullable columns to `document_blocks`; hits carry the scalar fields as `block_clause`, `block_heading_path`, `block_role`, `block_quality`,
> `block_derived`; `include=blocks` returns everything incl. `details`. Design `docs/superpowers/specs/2026-12-11-rich-blocks-design.md`,
> plan `...plans/2026-12-11-rich-blocks.md`, record `docs/rich-blocks-verification.md` (real server on an upgraded 0.5.0 store: 15/15),
> parser brief `docs/guide/parser-brief-rich-blocks.md`. **Next:** Project 2 = retrieval fixes (abbreviation-aware segmenter, `dedupe_blocks`,
> `segments_only`, compact output) plus `verify` (bulk quote check), per-document toc, batch block read; Project 3 = intra-document reference
> edges, missing-norms report, obligation (shall/must) index. **Parked:** `match_count` beside `total`, cross-lingual retrieval (SMOS-005).
> Not in this repo: `smos.py` / the `smos-readonly` skill (encoding, session log, SKILL.md notes). Version is still 0.5.0; release is the Governor's call.

## Session 13 (2026-11-05): SYS.2 traceability support, built on `main`, NOT yet tagged

> From the tool-user pipeline's phase-2 ledger. SYS.2 verification requirements will reach SMOS through Codebeamer and a future parser
> (the pipeline itself never writes to SMOS). Built: edge type `verifies` (RequirementsAdapter; SYS.2 -> SYS.1 only, norms go through
> `cites`); `/requirement-context` walks it both ways (`verifies` / `verified by`); a `cites` edge may carry `metadata.anchors`
> (`clause`, `quote`, block range) and SMOS stamps `target_hash` at link time, so each anchor reads `current` / `stale` / `unverified`;
> normative items carry `doc_tags` and `edition_status` read live from the target's `status:<x>` tag; `external_handle.version` and
> `deep_link` are stored and listed (P2-006); hits carry `rank` and `rank_score` (SMOS-013; `score` stays cosine). 1209 tests pass.
> Not run against a real server or store yet. **Edges are unique per (source, target, type)** and a duplicate is silently ignored:
> several clauses of one norm must go in one `cites` link as `anchors`. **Parked:** the confidence field (`(1+cosine)/2` mean over the
> returned hits, compressed scale, no "nothing relevant" signal) waits for two benchmark runs at the current and a larger corpus size;
> baseline today 0.807 on-topic, 0.662 off-topic at 9,970 segments. **Next:** the issue-submission endpoint (special issue token,
> admin approval, upload to GitHub issues after authentication): brainstorm first, own session.

## Earlier: session 11 (2026-10-30)

> **Session 11 built and PUBLISHED release v0.4.0 (2026-10-30, tag on c3bca94, pushed; Debian update and a try of the Settings page pending on the Governor).** Token lifecycle: tokens expire
> after 30 days (admin migration 6), Extend 30 days in the last 3 days, Rotate (old secret dead at once, one-time claim link, fresh 30 days,
> same token). New admin page **Settings** (`/admin/settings`): Backup (store only, never `admin.db`), Load backup (validated offline,
> safety copy, automatic post-load check and rollback, crash recovery at startup), Pentest mode (empty throwaway store in
> `pentest-store/`, live files untouched, banner, `/api/v1/health` reports `pentest`). Shared mechanism `smos/admin/storeops.py`.
> Design `docs/superpowers/specs/2026-10-30-token-lifecycle-and-settings-design.md`, plan `...plans/2026-10-30-token-lifecycle-and-settings.md`,
> record `docs/token-settings-verification.md` (1139 tests pass; 29/29 checks against a real server), runbook
> `docs/runbooks/backup-and-pentest.md`. **Review package 9 for Codex:** `docs/superpowers/review/2026-10-30-9-review-package.md`
> (diff `0900a0e..HEAD`); **Codex review 9 is resolved** (1 High + 1 Moderate fixed, `docs/superpowers/review/2026-10-30-9-review.md`, 1145 tests). **Next:** release per `docs/RELEASING.md`
> (version is already `0.4.0` in `smos/__init__.py`; the Governor decides 0.4.0 vs 0.3.5), update Debian, try the Settings page there.
> The optimization ideas of session 10 (embedding cache, embed outside the lock) were deliberately put on hold by the Governor.

## Earlier: session 10 (2026-10-29)

> **Session 10 published release v0.3.4 (2026-10-29; pushed and tagged; Debian update + Quick + Standard x2 pending on the Governor).** Contents: the BM25 keyword search is now a numpy
> inverted index (`smos/memory/bm25_index.py`, read-write lock in `smos/memory/rwlock.py`, exact same scores/order as the old
> rank_bm25 class, which lives on as the test oracle `tests/bm25_reference.py`); `SMOS_TORCH_THREADS` setting
> (`smos/memory/embeddings.py`, unset = old behavior); benchmark error analytics (`smos/bench/errorlog.py`, an "Request errors" section on
> the report, server-log digest); per-metric comparison flags calibrated from two Standard runs. Design
> `docs/superpowers/specs/2026-10-29-bm25-index-design.md`, plan `docs/superpowers/plans/2026-10-29-bm25-index.md`. 1069 tests pass; no
> file that forces a rebuilt image changed, so the dashboard update works. v0.3.4 is the latest published release.
> **Next:** on Debian: update from the dashboard, Quick, Standard twice (and the
> `SMOS_TORCH_THREADS` 1 vs 2 comparison, `docs/runbooks/benchmark.md`), and read the new Errors section (the intermittent writer errors of
> the mixed test were never explained). Benchmark results from the company host are company data: never put them in the repo.
> **Found with the new error analytics and FIXED in 0.3.4:** a real server under mixed read/write load sometimes answered a query with 500
> (`SystemError`/`cannot commit - no transaction is active`): one sqlite connection shared by `VectorStore` and `GraphStore` under two
> different locks. Both now use one `RLock`; see `docs/benchmark-verification.md` section 8. Codex review 8 (1 Important + 3 Minor) is
> resolved there. Follow-up idea: queries still embed while holding that lock; moving `embed()` out of `_query_internal`'s lock would
> let both cores embed in parallel.
> Dev-PC micro-benchmark `tests/bench_bm25.py`: roughly 80x faster per query at 5,000 segments and 230x at 25,000 (old vs new), 100,000
> segments about 1 ms; the Debian effect on throughput (GIL, both cores) is still unmeasured.

> **Latest handoff (read first):** `docs/handoffs/2026-12-12-0100-references-missing-obligations-built.md`.
> **Previous handoff:** `docs/handoffs/2026-12-11-1900-rich-blocks-built-next-retrieval-fixes.md` (rich blocks). Older: `docs/handoffs/2026-11-05-1500-sys2-traceability-built-next-issue-endpoint.md` (the issue-submission endpoint is still queued).
> Projects 1-6 are implemented. Open: the two Debian checks (`docs/guide-verification.md` section 4), choosing the next project from the
> debt list in `docs/guide/known-limits-and-roadmap.md`.

**Direction change: SMOS is becoming a standalone, self-hosted product** the Governor will
install in Docker inside their company for trial runs. A local agent and third-party parsers
(including ones the Governor writes) talk to it over the internal network. The built-in
generative AI and the MCP server are **removed**; summaries are supplied by callers.

The standalone effort is five projects plus the benchmark page (6), one design at a time, in this order:

| # | Project | Status |
|---|---|---|
| 1 | **Core**: no built-in AI, caller-supplied summaries, HTTP API + OpenAPI, bearer-token auth with invitation links, per-token usage, versioned migrations, minimal admin pages | **implemented and verified** (`docs/standalone-core-verification.md`) |
| 2 | Docker packaging: image, data volume, healthcheck, install guide | **done and running on the Governor's Debian machine** (`docs/docker-verification.md`, `docs/INSTALL.md`) |
| 3 | Full dashboard: metrics history (items, DB size, API load, hardware over time, top calls), line charts, layout A (single overview page) chosen in brainstorming | **implemented** (spec `2026-10-28-dashboard-design.md`, plan `2026-10-28-dashboard.md`); verification record `docs/dashboard-verification.md` |
| 4 | Self-update from **GitHub Releases** (not commits): version check, snapshot, rollback of code and data, update button + checker on the dashboard | **implemented and Codex-reviewed (review 4: 1 Critical + 3 Important + 1 Minor, all fixed with tests)**, 743 tests; real end-to-end run 33/33 (`docs/update-verification.md`); NOT yet run inside the Docker image; package (spec `2026-10-28-self-update-design.md`, plan `2026-10-28-self-update.md`, `docs/RELEASING.md`) |
| 5 | Documentation: guide for parser authors, agents and reporters (`docs/guide/`), tested example parser, guard tests | **implemented** (spec `2026-10-29-documentation-design.md`, plan `2026-10-29-documentation.md`, record `docs/guide-verification.md`); Codex review 6 resolved |
| 6 | **Benchmark page** (admin): run from the page (API in maintenance, throwaway store), chart report with HNSW verdict, comparison with the previous run, print-to-PDF, guaranteed cleanup, start only from the admin panel | **implemented** (spec `2026-10-29-benchmark-design.md`, plan `2026-10-29-benchmark.md`, record `docs/benchmark-verification.md`); Quick run, cancel and hard-kill verified for real on the dev PC; **Standard/Full not yet run (Governor, on Debian)**; Codex review 7 resolved (8 findings, `docs/benchmark-verification.md` section 7) |

Design: `docs/superpowers/specs/2026-10-28-standalone-core-design.md`.
Plan: `docs/superpowers/plans/2026-10-28-standalone-core.md`.

### Project 1 (Core) — what was built

- **Summaries:** `summaries(node_id, summary, source)` table; `VectorStore.set_summary /
  get_summaries / delete_summary`; `IngestionPayload.summary` + `summary_source`;
  `PUT /api/v1/nodes/{id}/summary` for any node. Retrieval returns exact text plus the stored
  summary (`null` when none).
- **AI removed:** `smos/llm/`, `openai`, Ollama, the file/repo tools, the MCP server
  (`smos/server.py`) and the installer (`smos/install/`). `compress` / `reflect` now store text
  the caller wrote and link it to its sources. Retrieval is `build_context()` returning
  `RetrievedContext {results, sources, confidence, mode}`.
- **API:** `smos/api` (FastAPI), `/api/v1/...`, OpenAPI at `/api/v1/openapi.json`. See
  `docs/API.md`. Every route except `/health` needs a bearer token.
- **Auth:** tokens are random, shown once, stored hashed. Issued only through one-time
  invitation links (`/claim/<secret>`): the admin creates an invitation, sends the link, the
  user presses *Create token*; the admin list shows who claimed it (time, IP, user agent).
  Admin login (scrypt), CSRF on admin forms, failed login/claim throttling.
- **Usage log:** one row per `/api/v1` call (token id, path, status, latency, sizes; never
  bodies) in `admin.db`; per-token view at `/admin/usage`.
- **Migrations:** `smos/storage/migrations.py`; forward-only, one transaction, backup file
  before upgrading; `SchemaTooNewError` if the data is newer than the code. Store DB and
  `admin.db` each have their own list. The graph tables are store migration 3 since 0.3.1 (were created by GraphStore; moved under
  the migration runner).
- **Packaging:** distribution `smos` 0.2.0, console script `smos-server`; admin templates are
  package data.
- **Removed with it:** the `smos-doc-sync` skill and its test, `docs/runbooks/scripts/ingest_code.py`,
  and benchmark scripts that depended on the removed code.

### Things to know

- Verified against the real running service (invitation flow, summaries, revoke) and the legal bench
  (unchanged). The real run caught one defect (document summary not visible on segment hits) which
  is fixed: results now carry `document_summary`.
- Codex reviewed `e903ff7..82c1a5c` (`docs/superpowers/review/`): 1 Critical + 4 Important, all fixed with tests
  (access-log secret redaction, per-document ingest lock, section summaries on hits, section-summary cleanup
  on re-ingest, usage-log retention). Details in `docs/standalone-core-verification.md` §5. 399 tests pass.
  A reverse proxy in front of SMOS needs its own `/claim/*` log handling (Project 2 install guide).
- **Token scopes (added after the Codex review):** tokens are `read` or `rw`, set per invitation
  (form defaults to read). Write endpoints live on `routes.write` behind `require_write` (403 for read
  tokens); `tests/test_api_scopes.py` pins the exact write-operation list, so a new endpoint fails the test
  until classified. Admin DB migration 2 (`scope` column, existing rows `rw`). 423 tests pass.
- Second Codex review (`82c1a5c..77165cc`): 3 Important, all fixed (ref-counted per-document locks, batched
  background usage pruning, router-level route-classification guard). 430 tests pass. Details:
  `docs/standalone-core-verification.md` §7.
- **Project 2 done:** `Dockerfile`, `compose.yaml`, `.env.example`, bundled model in `models/`, `docs/INSTALL.md`.
  Company network blocks Hugging Face and the PyTorch CPU index, so the image uses PyPI's GPU PyTorch (large) and
  the model is loaded from `SMOS_EMBEDDING_MODEL_DIR`. Open item: Swagger UI assets still come from a CDN.
- Debian install works (ingest + query verified from a client PC). Learned there: the network re-signs HTTPS (extra CA
  bundle in `certs/`, git-ignored), port 8765 was blocked while 8080 worked (`SMOS_HOST_PORT`), some browsers force
  HTTPS. Never put the employer's names/hosts in the repo (memory `feedback-no-company-data-in-repo`).
- Project 3 done (dashboard, `docs/dashboard-verification.md`); third Codex review: 4 Important, all fixed (usage-log bounds, off-loop dashboard, lock-free counts, cgroup validation) and the suite is now hermetic/offline (527 tests). Project 4 (self-update from releases) followed; see the table above and `docs/update-verification.md`.
- **No stored data exists** to migrate; migration 1 is a plain baseline.
- Development is on `main`; the future updater follows the remote `main`. `origin` is still
  far behind local `main` (nothing has been pushed).
- The Swagger page (`/api/v1/docs`) loads assets from a CDN; offline installs read the
  OpenAPI JSON directly.
- The Governor's user-scope MCP registration is now stale: `claude mcp remove smos --scope user`
  (not run by the assistant). See `docs/runbooks/environment.md`.
- The test suite runs in ~30 s now that no test calls a model (it was ~6 min).

### Parked work (not lost)

The earlier 5.5c idea (domain scope queries, bundle evidence for requirement review, a
`guidance` doctype for ASPICE/process documents) is parked. Agreed principle: **no new parallel
functions**; extend existing endpoints (parameters and output fields) and write an agent
playbook. Gaps found: results are top-k only and don't separate "reached by explicit link" from
"found by similarity only"; `normative` is hard-wired to `doctype:legal|standard`; parent
membership isn't used for domain membership.

## Prior phases (details in git history)

Phases 1-3 (BM25 hybrid retrieval, memory graph, agent primitives), Phase 5.1-5.5b (document
ingestion contract, segmentation, exact retrieval, markdown/legal adapters), Track C
(per-document citation namespacing), requirements ingestion and `requirement_context`.

## Standing technical debt

- `embed()` is called while holding `VectorStore._lock`.
- Tier labels are computed but don't drive eviction or search.
- `BM25Index.update()/remove()` rebuild fully per call.
- `GraphStore` has no corpus backfill (its tables are created by store migration 3 since 0.3.1).
- `GraphStore.traverse()` is undirected: a `contains` query from a section returns its parent too;
  consumers filter by node type.
- `do_ingest_document_schema()` is chunked and checkpointed (resumable), not atomic: readers can see a half-ingested document while it runs. By design.
- The admin DB shares one SQLite connection behind a lock; fine for a trial, revisit under load.

## Test commands

```bash
pytest tests/ -q
```

If a bare `pytest` reports "No tests collected", use `rtk proxy pytest tests/ -q` or
`python -m pytest tests/ -q`. `bench_*.py` / `scale_*.py` are standalone scripts.
