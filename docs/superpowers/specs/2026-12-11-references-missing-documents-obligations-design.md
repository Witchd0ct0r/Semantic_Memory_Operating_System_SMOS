# Block references, missing documents and obligations — design

Date: 2026-12-11. Status: awaiting Governor approval. Project 3 of 3 from the tool-review triage (1: rich blocks, 2: retrieval fixes and verify,
sentence packing: built). Parked, not here: `match_count`, cross-lingual retrieval.

## Intent and why

Evidence work on a long standard needs three things the review had to do by hand: follow "see 5.2" / "as per Annex E" to the block it names (about 15
references followed manually), find out which cited norms were never ingested (nine found only through repeated failed searches), and check every
"shall" (the whole of task B was done by reading every chapter). SMOS holds the exact blocks and, since rich blocks, their clauses, so it can answer
all three from stored data.

## Goals

- `GET /api/v1/missing-documents`: cited documents that were never ingested, with who cites them.
- `GET /api/v1/nodes/{node_id}/obligations`: every sentence with an obligation word, with its block, clause and role.
- A block can carry `refs` (parser-supplied); SMOS resolves them to blocks of the same document, and `GET /nodes/{id}/blocks` returns `refs` and `referenced_by`.

## Non-goals and anti-goals

- SMOS does not detect references in text: the parser sends them. No pattern matcher, no model.
- No cross-document block references (those stay `cites` links with anchors); no corpus-wide obligation scan; no stored obligations; no editable word list.
- Failure if: an obligation result points at text that is not in the block, a reference is marked `resolved` to the wrong block, or a missing document
  is reported although it has been ingested.

## Constraints

- Defaults and existing responses are unchanged; all new fields and routes are additive. Both new routes are read operations behind `require_token`
  (`tests/test_api_scopes.py` read list, `tests/test_api_auth.py`) and are documented in `docs/guide/*.md` (`tests/test_docs_guide.py`).
- Migration 7 is the only schema change; migrations 1 to 6 are not edited.
- Offsets are Unicode code points. Obligations use the abbreviation-aware sentence splitter, so "e. g." does not end a sentence.

## Approaches considered

- **A. Three read-side features, parser supplies references (chosen).**
- B. Fold them into `/documents` and `include=` options: overloads meanings (a document list holding non-documents, an include that scans); rejected.
- C. Detect and store references and obligations at ingest: needs a re-send of the corpus for every rule change; rejected.

## Design

### Missing documents

`GET /api/v1/missing-documents?tag=...&edge_type=...&limit=...&offset=...`. A missing document is a graph `document` node marked `placeholder` (a link
target that has not been ingested) with at least one incoming edge. Each row: `external_handle {system, native_id}`, `name`, `cite_count`, and
`cited_by: [{doc_id, doc_name, edge_type, clause}]` (`clause` from the edge metadata when present). `tag` (repeatable, all must be on the citing
document, as for `/documents`) and `edge_type` filter the citing entries; a row is dropped when none are left; `cite_count` counts the entries kept.
Sorted by `cite_count` descending, then `native_id`. `limit` 1 to 500 (default 100), `offset`; response `{total, documents}`. A document ingested later
stops being listed because its node is no longer a placeholder.

### Obligations

`GET /api/v1/nodes/{node_id}/obligations?role=...&ordinals=...&limit=...&offset=...`. For each stored block of the document that is not a heading, an
equation or `derived`: split its text with `_split_sentences`, and return each sentence containing an obligation phrase (case-insensitive, whole words):
English `shall`, `must`, `is to be`, `are to be`, `has to`, `have to`; German `muss`, `müssen`, `soll`, `sollen`, `darf nicht`, `dürfen nicht`, `ist zu`,
`sind zu`. Each result: `ordinal`, `clause`, `heading_path`, `role`, `block_type`, `sentence` (the exact text), `modal` (the phrase matched, first one),
`char_start`, `char_end` (offsets inside the block text, so `block_text[char_start:char_end] == sentence`). `role` (repeatable) keeps only blocks whose
role is one of those given (blocks with no role are excluded when the filter is used); `ordinals` (comma-separated) restricts blocks. Sorted by block ordinal
then position. Response `{doc_id, document_hash, complete, total, obligations}` with `limit` 1 to 5000 (default 500) and `offset`. A node that is not a
document is 404; a document with no stored blocks returns an empty list.

### References

Contract: `ContentBlock.refs: list[BlockRef]`, `BlockRef {label: str, target_clause: str}`, both non-blank, at most 100 per block; their text counts toward
the payload size cap. Migration 7 creates `block_refs (id INTEGER PRIMARY KEY, doc_id, ordinal, seq, label, target_clause, status, target_ordinal)`
with an index on `(doc_id, ordinal)` and one on `(doc_id, target_ordinal)`. At ingest (after the blocks are known, including the unchanged-re-send path)
SMOS matches each `target_clause` against the `clause` of the same document's blocks after normalising both (case-folded, whitespace collapsed, one
trailing period stripped): one match gives status `resolved` with that ordinal, none gives `unresolved` (no target), several give `ambiguous` with one row
per candidate. Re-ingest replaces the document's rows. `read_blocks` (so `GET /nodes/{id}/blocks`) adds to each block `refs: [{label, target_clause, status,
targets: [ordinals]}]` and `referenced_by: [{ordinal, label}]` (blocks whose resolved or ambiguous refs point at this one). Documents ingested before this
version show empty lists until re-sent. Hits and `include=blocks` on `/text` are unchanged.

## Left to the builder

Exact regex construction for the obligation phrases, table and index names, pydantic model names and error wording, how `missing-documents` reads the
graph (a join in SQL or the `list_documents` style in Python), test layout, and whether a block that references its own clause is reported (suggested: kept,
status `resolved`).

## Designer's calls (check these)

1. Obligations are computed per document at request time; a corpus-wide view is a loop over `GET /documents`.
2. `role` filter excludes blocks without a role; without the filter nothing is excluded.
3. Missing documents report every edge type, not only `cites` (a `verifies` or `parent_of` target that was never ingested is equally missing); `edge_type` narrows it.
4. Reference resolution is exact on the normalised clause; no fuzzy match, no "5.2" to "5.2.1" fallback.
5. Documents ingested before migration 7 show no references until re-sent.
