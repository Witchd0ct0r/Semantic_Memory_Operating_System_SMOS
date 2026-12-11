# SMOS Architecture Analysis

> Architecture of SMOS 0.6 (standalone service). The built-in generative AI and the MCP
> server are gone: SMOS stores exact text, retrieves it, and returns any summary a caller
> supplied. Everything is reached through the authenticated HTTP API in `smos/api`.
> Design record: `docs/superpowers/specs/2026-10-28-standalone-core-design.md`. Later design
> records are in `docs/superpowers/specs/` (rich blocks, retrieval fixes and verify, sentence
> packing, references / missing documents / obligations).

---

## 1. End-to-End Data Flow

### 1.1 Write Path — `POST /api/v1/memories`

```
HTTP client → bearer-token check [api/deps.py] → usage-log middleware [api/app.py]
  │
  ├─ post_memory() [api/routes.py] — content min 10 chars
  │    └─ MemoryObject(type, content, timestamp=utcnow(), tags)
  │
  ├─ optional caller summary → VectorStore.set_summary(id, text, source)   [summaries table]
  │
  └─ VectorStore.store(memory) [memory/vector_store.py]
       acquire _lock
       │
       ├─ embed(memory.content) → 384-dim float32  (CPU-bound, holds _lock)
       ├─ sqlite3 INSERT INTO memories → commit() → row_id = lastrowid
       ├─ faiss.IndexIDMap.add_with_ids(vector, [row_id])
       ├─ if count % save_interval == 0: faiss.write_index()
       release _lock
       │
       append memory.id to _new_ids (under _new_ids_lock)
       │
       └─ if count % 50 == 0: LifecycleManager.on_insert()
            └─ daemon thread: _promote_tiers() → _deduplicate()

Return: memory.id (UUID)
```

### 1.2 Read Path — `POST /api/v1/query`

> **Updated for Phase 1 (BM25 hybrid retrieval, merged 2026-07-02, commit `b890a19`).**
> `_classify_domain` and the fixed 70/30 rerank are gone — see below.

```
HTTP client → bearer-token check
  └─ semantic_query() → build_context() [compression/context_builder.py]
       │
       ├─ eligible = store.resolve_tag_filter(tags / tags_all / tags_none)   [memory_tags index, 0.5.0;
       │    no fallback: a scope that matches nothing returns nothing]
       ├─ store.query_domain(query, k=max((offset+k)×4, 20), eligible)  [FAISS id selector]
       │    └─ VectorStore._query_internal()
       │         acquire _lock
       │         ├─ embed(query) → vector  (CPU-bound, holds _lock)
       │         ├─ faiss.search(vector, n) → scores[], row_ids[]
       │         └─ for each id: SELECT ... WHERE row_id=?  (N round-trips)
       │         release _lock
       │
       ├─ store.bm25.query(query, k=candidate_k, allowed=eligible.uuids) → (uuid, score) pairs
       │    zero-score entries (no term match) filtered out before fusion
       │
       ├─ _rrf_merge(vector_results, bm25_results, top_k=k×2)
       │    └─ score = 1/(60+rank_vector) + 1/(60+rank_bm25), summed per uuid
       │
       ├─ hydrate merged uuids: prefer vector hit (carries FAISS distance);
       │    BM25-only hits fetched via store.get_by_uuid(), distance defaulted
       │
       ├─ final sort: (rrf_score, term_overlap) — RRF is the primary key,
       │    term overlap only breaks ties between equal/near-equal RRF scores
       │
       ├─ optional shaping, on the sorted list BEFORE the offset/k slice (0.6):
       │    segments_only → drop hits without a doc_id;  dedupe_blocks → keep the best hit per
       │    (doc_id, block), found with store.block_containing(). When either is on, the candidate
       │    pool and the RRF top_k are widened ×5 so a page stays full.
       │
       └─ to_retrieved_context(top_k, store, compact, block_text)
            ├─ exact stored text for each hit
            ├─ store.get_summaries(ids) → caller-supplied summary (null when none)
            ├─ metadata block_*: the parser block the hit sits in (ordinal, range, type, clause,
            │    heading_path, role, quality, derived); null for notes and pre-0.5 documents
            ├─ compact → null the repeated section/document summaries, drop tier/timestamp/source_ids
            ├─ block_text → metadata.block_text via block_reader.read_blocks (one rebuild per document)
            └─ confidence = 1 - mean(distance)/2, clamped; mode = extractive | uncertain

Return: RetrievedContext {results[{id, content, summary, summary_source, score, metadata}],
                          sources, confidence, mode}   — no text is ever generated
```

### 1.3 Structured Document Path — `POST /api/v1/documents`

> Added after Phase 5.5 and the requirements work (2026-10-13). Source of truth for the
> payload fields is [docs/API.md](./docs/API.md) and the generated OpenAPI (`/api/v1/openapi.json`).

Documents that must be stored **exactly** and **linked** bypass the lossy summary path:

```
HTTP client → POST /api/v1/documents[?force=true] (body = IngestionPayload)
  ├─ pydantic validation                     (type/schema error → HTTP 422, not quarantined)
  └─ do_ingest_document_schema(payload, store, adapter=None, force=False)   [tools/ingest_tools.py]
       ├─ validate_payload()  — errors → quarantine_payload() → {"status":"quarantined", ...}
       │    (block-level rules: heading levels, table grids, equation/figure details, refs, size cap
       │     that also counts rich text)
       ├─ doc_id = sha1("system:native_id")[:16]          (idempotent upsert key)
       ├─ blocks_to_full_text() → full_text + block spans;  content_hash (of the text only)
       ├─ checkpoint: complete or changed content → delete_document_segments() (re-sync);
       │              in-progress with same hash → resume;  unchanged re-send → _refresh_unchanged
       │              (keeps segment ids; refreshes blocks, refs, node, links, summary) unless force=true
       ├─ build_span_tree(): structural (the payload's own block spans) → semantic valleys →
       │    _pack_spans for what is still over 800 characters (0.6): whole sentences packed up to 700
       │    characters (abbreviation-aware _split_sentences), a sentence over 700 cut at line breaks,
       │    a single line over 700 cut into fixed windows. Spans tile the text exactly.
       ├─ save_blocks(): document_blocks rows (ordinal, range, type, clause, heading_path, role,
       │    quality, derived, details JSON) — written from the payload, never from the segmenter
       ├─ save_block_refs(resolve_refs()): block_refs rows, each parser-supplied ref matched to the
       │    same document's block clauses (resolved | ambiguous | unresolved)
       ├─ graph.upsert_node(doc_id, "document", name, metadata{domain_tags, doc_type, system,
       │                                                      native_id, metadata})
       ├─ store_batch(segments) in chunks of 64, tags = domain_tags + "doctype:<doc_type>",
       │    save_checkpoint() after every chunk
       ├─ _wire_containment(): document --contains--> section --contains--> segment
       ├─ _wire_references(): adapter.extract_references() → segment --edge--> concept:{name}
       │    (targets the adapter marks document-local → concept:{doc_id}:{name})
       ├─ wire_source_links(): document --edge_type--> document   [ingest/link_wiring.py]
       │    owned edges (origin="source_link") replaced; unknown targets → placeholder document node
       ├─ save_checkpoint(status="complete")
       └─ payload.summary → set_summary(doc_id) (cleared on re-sync when absent)

Return: {status:"success", doc_id, segment_count, segment_ids, section_count,
         reference_count, link_count, resumed}
```

Notes:

- Over HTTP no domain adapter is passed (a no-op adapter is used), so `reference_count` is 0 and
  relationships come from `source_links`. In-text citation/term extraction (`MarkdownAdapter`,
  `LegalAdapter`) is available through the Python entry point.
- `GraphStore.upsert_node` (not `add_node`, which is `INSERT OR IGNORE`) refreshes the document
  node on re-sync and upgrades placeholders; a re-sync therefore also updates `doc_name`.
- Containment (`contains`) is reserved for document structure. Item-to-item hierarchy uses
  `parent_of`, and `reconstruct()` / re-sync only walk `contains`.
- `LegalAdapter` provision citations are scoped per document
  (`concept:{doc_id}:{name}`), so two regulations' "Article 3" no longer collide; defined terms
  stay global so they can join across documents.

### 1.4 Requirement Context Path — `POST /api/v1/requirement-context`

```
HTTP client → POST /api/v1/requirement-context {text|doc_id|system+native_id, level,
                                domain_tags, normative_tags, declared_links, token_budget, k}
  └─ requirement_context(store, ...)   [memory/requirement_context.py]
       ├─ resolve: stored item (document node, reconstruct() text, tags) and/or draft text
       ├─ declared links → hop-1 seeds (`declared <edge>`), unknown targets → unresolved_links
       ├─ linked:  BFS over depends_on / parent_of / member_of, both directions, ≤ 2 hops,
       │           placeholders omitted (reported), cycles cut by a visited set
       ├─ candidates: store.query(text) ⊕ bm25.query(text) → RRF, pool = max(k·100, 1000)
       ├─ peers:   one best segment per document; same level:/domain tag; not normative,
       │           not already linked; near_duplicate at cosine ≥ 0.90
       ├─ normative: explicit `cites` targets first, then doctype:legal|standard segments,
       │           optional normative_tags scope
       ├─ coverage: has_upstream, has_downstream, near_duplicates, normative_by_source,
       │            unresolved_links
       └─ per-section budget = token_budget // 3; first item clipped rather than dropped

Return: {query, linked, peers, normative, coverage, truncated}   — no model call anywhere
```

### 1.5 Block Read Path — `GET /api/v1/nodes/{id}/blocks`  (0.6)

```
HTTP client → GET /nodes/{id}/blocks?ordinals=3,4 | around=5&radius=2 | text=false
  └─ read_blocks(store, doc_id, ordinals, with_text)   [memory/block_reader.py]
       ├─ graph node must be a `document` (else 404)
       ├─ reconstruct(store, doc_id) → text, complete, document_hash   (one rebuild per call)
       ├─ document_blocks rows → selected blocks; text = text[char_start:char_end]
       └─ block_refs rows → refs (grouped per reference, with target ordinals) and referenced_by

Return: {doc_id, document_hash, char_length, complete, blocks[], missing[], block_count}
```

`read_blocks` is the one place that slices stored text by block. `block_text` on hits, `POST /verify`
and `GET /nodes/{id}/obligations` all read through it, so they agree character for character.

### 1.6 Verify Path — `POST /api/v1/verify`  (0.6)

```
HTTP client → POST /verify {checks:[{doc_id, ordinal, quote}]}   (1 to 200)
  └─ verify_quotes(store, checks)   [memory/verify.py]
       ├─ group by document; read_blocks once per document
       ├─ unknown document / no stored blocks / unknown ordinal / incomplete text → unknown_block
       ├─ derived block (a figure description) → derived, never evidence of the source's wording
       ├─ block_text.find(quote) → exact (+ range inside the block)
       ├─ else collapse whitespace runs on both sides → whitespace_normalized (+ range in the original)
       └─ else not_found          (whitespace only: no Unicode compatibility folding)
```

### 1.7 Derived Views — obligations and missing documents  (0.6)

Both are computed from stored data when asked; nothing extra is stored.

- `GET /nodes/{id}/obligations` — `find_obligations()` [memory/obligations.py]: for each block that is
  not a heading, equation or derived, split into sentences (the same abbreviation-aware splitter) and
  return those matching an English or German obligation phrase (whole words), with block, clause, role
  and offsets inside the block text.
- `GET /missing-documents` — `VectorStore.list_missing_documents()`: graph `document` nodes marked
  `placeholder` (link targets never ingested) with at least one incoming edge, with the citing
  documents; filters by the citing document's tags and by edge type; a document leaves the list the
  moment it is ingested, because ingest overwrites the placeholder node.

---

## 2. Lock Contention Map

| Lock | Guards | Held by |
|---|---|---|
| `VectorStore._lock` | FAISS index + SQLite connection + `_insert_count` | All store/query/delete/tier operations |
| `VectorStore._new_ids_lock` | `_new_ids: list[str]` | `store()` append; `_drain_new_ids()` clear |
| `LifecycleManager._running` | "cycle running" flag (semaphore) | `_run_cycle()` — non-blocking acquire |
| `app.state.admin_lock` | the shared `admin.db` connection (tokens, usage log, sessions) | token auth, usage middleware, admin pages |

### Key contention scenario

`store()` and `_query_internal()` both call `embed()` while holding `_lock`. `SentenceTransformer.encode()` is CPU-bound (10–200ms on CPU). While embedding runs, **all** concurrent query, store, and delete calls block. The server is effectively single-threaded for vector operations.

**No deadlock risk** — `_lock` and `_new_ids_lock` are never held simultaneously.

---

## 3. Failure Mode Catalogue

### Caller supplied no summary
Not a failure: retrieval returns the exact stored text and `summary: null`. Nothing is synthesized to fill the gap, so results stay trustworthy; the parser decides whether summaries exist.

### Newer or failed schema
`run_migrations` (storage/migrations.py) refuses to open a data directory whose `schema_version` is newer than the code (`SchemaTooNewError`). Pending migrations run in one transaction after a file backup (`metadata.db.bak-v<N>`); a failure rolls the database back untouched. Store migrations: 1 baseline, 2 memories type index, 3 graph tables, 4 `memory_tags`, 5 `document_blocks`, 6 rich block columns (nullable), 7 `block_refs`.

### Document ingested before a feature existed
Not an error. A document ingested before 0.5.0 has no stored blocks (hits show null `block_*`, `GET /nodes/{id}/blocks` returns an empty list, `verify` answers `unknown_block`); one ingested before 0.6 has null rich fields, no references and its old segment cuts. A re-send fills the blocks and fields; `?force=true` also re-cuts the segments (new segment ids, segment summaries and links dropped).

### Incomplete document text
While a document is mid-ingest its segments do not tile the text. `read_blocks` passes `complete: false` through, `verify` reports `unknown_block` (`incomplete document`) instead of guessing, and offsets must not be trusted.

### FAISS index corrupted
`_load_or_create_index()` catches the read error and returns a fresh empty index. `_rebuild_index_if_stale()` detects the divergence (FAISS count = 0, SQLite count = n) and re-embeds all rows from SQLite in batches of 256. SQLite is the authoritative store — full recovery on next startup.

### SQLite locked (external writer)
WAL mode allows concurrent readers but an external write lock will block INSERT calls. If INSERT raises after FAISS `add_with_ids` already ran, the FAISS entry exists without a SQLite row — **divergence**. Resolved on next startup by `_rebuild_index_if_stale()` (SQLite wins, orphaned FAISS entry is dropped).

### Lifecycle cycle failure
All exceptions in `_run_cycle()` are swallowed (`except Exception: pass`). The `_running` lock is released in `finally`. Next cycle fires at the next 50th insert.

---

## 4. Scaling Characteristics

### Per-operation complexity

| Operation | Complexity | Notes |
|---|---|---|
| `embed(text)` | O(L) | CPU-bound; scales with sequence length |
| `IndexFlatIP.search(query, k)` | **O(n·d)** | Brute-force — primary scaling bottleneck |
| `IndexIDMap.remove_ids` | O(n) | Full index scan to reconstruct |
| SQLite INSERT | O(log n) | B-tree on uuid |
| SQLite SELECT by row_id | O(log n) | Indexed primary key |
| `_promote_tiers()` | O(n) | Every 50 inserts |
| `_deduplicate()` | O(M·n) | M new inserts × O(n) FAISS search each |
| `delete()` | O(n) + disk write | Triggers full index save |

### Scaling ceiling by corpus size

| Corpus | Bottleneck | Notes |
|---|---|---|
| 0–5K | None significant | All operations fast |
| 5K–50K | FAISS O(n·d) search | 100–1000ms query latency on CPU |
| 50K+ | FAISS + O(M·n) dedup cascades | Interactive latency breaks down; IVF/HNSW needed |

**The benchmarks (14ms P95 at 100K) reflect SIMD-accelerated hardware. On CPU-only hardware the ceiling is closer to 10K–20K before query latency becomes noticeable.**

**Measured with the admin Benchmark page (dev PC, 12 cores, one Quick run on generated text, 2026-10-29; see
`docs/benchmark-verification.md`):** query p95 went from 30 ms at 516 segments to 60 ms at 5,157. Vector search stayed at 2-3 ms; BM25
grew from 1.8 ms to 21.5 ms and is already over half of a query's retrieval time, while embedding the question took about 12 ms.
So the 100-1000 ms estimate for 5K-50K above was not observed at 5K on this machine, and the first thing that grows is the BM25 scan,
not FAISS. Peak throughput was about 23 requests/s with one server process (CPU-bound: more parallel clients only add latency). These
are single-run numbers from the dev PC, not from the target hardware; run the Benchmark page on the installed device for its own figures.

---

## 5. Known Design Issues

These were identified during self-analysis and are tracked for future releases.

### High priority

1. **`embed()` called while holding `_lock`**  
   Moving `embed()` outside the lock (compute embedding, then acquire lock to insert) would allow concurrent embedding and significantly improve throughput under load.

2. ~~**N SQLite round-trips per query result**~~ — **Resolved in 0.3.1**: `_query_internal()` reads all hits
   with one `WHERE row_id IN (...)` SELECT (chunked below SQLite's variable limit), and the hybrid
   retrievers hydrate BM25-only hits through `VectorStore.get_many()` instead of one `get_by_uuid()` each.

3. ~~**No input size guard before LLM calls**~~ — **Gone in 0.2**: SMOS no longer calls a model.

### Medium priority

4. ~~**Domain classification is effectively dead code**~~ — **Resolved in Phase 1**
   (2026-07-02). `_classify_domain` and the fixed 70/30 rerank were removed; replaced
   with BM25 hybrid retrieval via Reciprocal Rank Fusion (see §1.2). `tags` filtering
   on `query_domain` is still opt-in/caller-supplied, not automatic classification.

5. **`delete()` saves the full FAISS index on every single deletion**  
   Should batch saves or defer to the periodic `save_interval` logic.

6. **`lru_cache` on `_get_model()` is not thread-safe during first population**  
   If two threads call `embed()` simultaneously before the model is cached, both may attempt model load concurrently.

7. **RESOLVED (0.3.4) — `BM25Index` full-rebuild cost and serialized queries**
   The index used `rank_bm25.BM25Okapi`: every add or remove rebuilt the whole index, and every query scored every
   document in pure Python under one lock, so keyword search cost grew with the size of the store and concurrent queries
   ran one after another. `BM25Index` is now a numpy inverted index (postings per word): a query touches only the
   documents that contain its words, add and remove are incremental (removed documents are marked dead and the index
   compacts itself past 25% dead), and queries share a read lock (`smos/memory/rwlock.py`) while mutations are
   exclusive. Scores, ordering and tie-breaks are unchanged: `tests/bm25_reference.py` keeps the old implementation as an
   oracle and `tests/test_bm25_equivalence.py` compares the two on random corpora and operation sequences.
   `tests/bench_bm25.py` measures old against new.

### Added with 0.6

13. **Block reads rebuild the document text per request.** `read_blocks` (so `GET /nodes/{id}/blocks`, `block_text`, `verify`
    and `obligations`) runs `reconstruct()` once per distinct document: all of its segments are fetched and joined. Fine for
    chapters; a call that spans many large documents is slower, and `k` is capped at 100. Caching the rebuilt text per
    `document_hash` would remove it.
14. **`list_missing_documents` scans every document node** and the incoming edges of each placeholder in Python. Not measured on
    a large store.
15. **Sentence packing is greedy and only as good as the sentence splitter.** A single line over 700 characters is still cut into fixed
    windows, and the splitter is rule-based (a small English/German abbreviation list), so an unlisted abbreviation can still end a
    sentence early. Packing to 800 characters lowered recall in the generated-corpus check, hence 700 (`docs/segment-packing-verification.md`).
16. **References and clauses are only as good as the parser.** SMOS resolves `refs` by exact normalised clause inside one document and does not
    detect references in text; blocks without a clause never match.

### Added with Phase 5 / requirements work

11. **NEW (Phase 5 / requirements) — bounded candidate pool for `peers`/`normative`**
    Both sections are filtered by tag out of one shared hybrid candidate pool
    (`max(k·100, 1000)`). A corpus with far more requirement segments than the pool can
    push every relevant legal/standard segment out, and `coverage.normative_by_source` then
    reports a gap that does not exist. A tag-indexed lookup (rank only normative segments)
    would remove the bound.

12. **NEW — near-duplicate threshold is a default** (cosine ≥ 0.90), validated only on
    synthetic fixtures. Calibrate against real requirement data before trusting it.

### Low priority

8. **Input validation lives in two places** — the API routes (`_too_short`) and `semantic_tools._validate_text()` both enforce the 10-char minimum.

9. **Tier promotion is insertion-order-based, not recency-based** — the oldest 25% of entries (by row_id) are always "cold" regardless of how recent they are.


---

## 6. Strengths

- **Crash recovery** — SQLite is the authoritative store; FAISS is always rebuildable.
- **No generative dependency** — retrieval returns exact text plus caller-supplied summaries; there is no model to be down, slow or wrong.
- **Authenticated by default** — every API call needs a bearer token; tokens are issued through one-time invitation links and stored only as hashes.
- **Batch operations** — `delete_batch`, `update_tiers_batch` reduce lock acquisitions.
- **Lifecycle guard** — `_running` non-blocking acquire prevents cycle pile-up under insert pressure.
- **Versioned storage** — numbered forward-only migrations with a pre-upgrade backup and all-or-nothing rollback.
- **Provable quotes** — blocks are stored from the parser's own payload, one reader slices them, and `verify` reports exactly how a quote matched
  (exact, whitespace only, or not at all) and refuses parser-written text as evidence.
- **WAL mode** — allows SQLite readers during writes; reduces metadata-read lock pressure.
- **BM25 hybrid retrieval (Phase 1)** — Reciprocal Rank Fusion over FAISS vector search
  and BM25 (Okapi scoring) fixes exact-term queries (function names, error codes, identifiers)
  that pure vector search missed. Exact-term recall gate: 1.00 hybrid vs 0.33
  vector-only on a tuned corpus.
