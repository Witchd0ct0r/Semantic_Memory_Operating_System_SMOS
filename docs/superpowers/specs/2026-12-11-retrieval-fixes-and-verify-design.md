# Retrieval fixes, block reads and `verify` — design

Date: 2026-12-11. Status: awaiting Governor approval. Project 2 of 3 from the tool-review triage (1: rich blocks, built; 3: reference
edges, missing-norms report, obligation index). Parked, not here: `match_count` beside `total`, cross-lingual retrieval.

## Intent and why

The same review that led to rich blocks found that retrieval was correct but costly to use: hits cut mid-sentence at "e. g.", several hits from
one block filling `k`, document-level abstracts taking result slots, a ~400-character `document_summary` repeated on every hit, and no way to
read several blocks, list a document's blocks or check quotes in bulk. The reviewer wrote client scripts for each (165 quotes checked with
several hundred single reads). `verify` is the trust step of any evidence workflow and belongs in the store that holds the exact text; doing the slicing
on the server also removes the client-side encoding corruption the review hit on Windows.

## Goals

- Segments stop ending on abbreviations such as "e. g." and "z. B.", and an existing document can be re-cut by re-sending it with `force`.
- `/query` and `/recall` (hybrid and repo strategies) can return one hit per block, only document segments, a compact shape, and the whole block text.
- `GET /nodes/{id}/blocks` reads chosen blocks (exact text plus rich fields) and doubles as the per-document table of contents.
- `POST /verify` checks quotes against cited blocks and reports exactly how each matched.

## Non-goals and anti-goals

- No new storage, no migration, no model. Existing blocks and segments are the source.
- No change to ranking, scoring, `total` or paging semantics. Defaults keep today's behaviour byte for byte.
- No Unicode compatibility folding in `verify`: it would hide garbled glyphs and let a wrong quote pass. Failure if `verify` ever returns a positive for text that is not in the block.
- Not in this repo: the `smos.py` client, the skill, encoding flags, session log.

## Constraints

- Every new request field is optional with a default that preserves the current response; new response fields are additive.
- Auth: both new routes are read operations behind `require_token`; `tests/test_api_scopes.py` pins the read list and
  `tests/test_api_auth.py` the protection, so both lists get the new routes on purpose.
- Offsets are Unicode code points, as everywhere else.

## Approaches considered

- **A. Extend existing endpoints plus two new ones (chosen).** Options on `/query`/`/recall`, `GET /nodes/{id}/blocks`, `POST /verify`, segmenter guard, `force`.
- B. Only extend existing endpoints (`include=blocks,text`), leave verification to clients. Rejected: the trust step stays outside the store and the encoding problem stays.
- C. Verification as a flag on `/query` hits. Rejected: a search result and a quote check are different questions.

## Design

### Segmenter guard (`smos/ingest/segmenter.py`)

`_split_sentences` skips a sentence boundary after a period when the token before it is a known abbreviation (English and German list:
`e.g.`, `i.e.`, `approx.`, `cf.`, `vs.`, `fig.`, `tab.`, `no.`, `z.B.`, `d.h.`, `bzw.`, `ca.`, `usw.`, `vgl.`, `abs.`, `nr.`, `bspw.` and the like, case-insensitive),
or when it is a single letter and the next token is a lowercase word or another single letter followed by a period (the "e. g." / "z. B." shapes).
"Annex A. The" still splits. Only newly ingested or changed documents are affected: an identical re-send keeps its segments.

`POST /documents?force=true` skips the unchanged-re-send fast path so the document is rebuilt with the current segmenter. Cost, stated in the
docs and the response (`"segments_kept": false`): segment ids change and segment-level summaries and links are dropped, exactly as for a changed text.

### Query options (`QueryIn`, and `RecallIn` for strategies hybrid/repo)

| Field | Default | Effect |
|---|---|---|
| `dedupe_blocks` | false | Keep only the best-ranked hit per (document, block); hits without a block are unaffected. Applied to the full ranked list before `offset`/`k`, so pages stay stable and non-overlapping. |
| `segments_only` | false | Drop hits that do not belong to a document (plain notes and document-level items); applied before paging. `total` is unchanged (scope size, as today). |
| `compact` | false | Drop `section_summary(_source)`, `document_summary(_source)` and `summary_source`, and the metadata keys `tier`, `timestamp`, `source_ids`. Keeps `summary`, ids, scores, rank, tags, offsets and all `block_*` keys. |
| `block_text` | false | Each segment hit gains `block_text`: the exact text of its block (`null` when unknown). |

`block_text` reads through one shared helper (below), once per distinct document. `/requirement-context` gets `dedupe_blocks` for its normative
items (the review saw 4 of 5 from one block); it does not get the other options.

### Block reads (`GET /nodes/{node_id}/blocks`)

One shared helper module `smos/memory/block_reader.py`: `read_blocks(store, doc_id, ordinals=None, with_text=True) -> dict` returning
`{doc_id, document_hash, char_length, complete, blocks: [...]}`; each block carries `ordinal`, `char_start`, `char_end`, `length`, `block_type`, the
rich fields and `details`, and `text` when requested. It rebuilds the document text from its segments (`reconstruct`) and slices by stored offsets.
The route takes `ordinals=3,4,9` or `around=<ordinal>&radius=<n>` (radius default 1, max 10), and `text=true|false`. With `text=false` and no selector
it lists every block of the document, which is the table of contents. With `text=true` a selector is required (the whole text is
`GET /nodes/{id}/text`). At most 200 blocks per call. A node that is not a document returns 404; a document with no stored blocks (ingested before
0.5.0) returns `blocks: []`; `complete: false` is passed through.

### `POST /verify`

Body `{checks: [{doc_id, ordinal, quote}, ...]}`, 1 to 200 checks, `quote` non-empty. Response `{results: [...]}` in input order; each result
echoes `doc_id`, `ordinal`, `document_hash` and has `status`:

| Status | Meaning | Extra fields |
|---|---|---|
| `exact` | the quote occurs character for character in the block | `char_start`, `char_end` (offsets inside the block's text) |
| `whitespace_normalized` | it matches only after runs of whitespace are collapsed to one space on both sides | `char_start`, `char_end` in the original block text |
| `not_found` | neither | none |
| `derived` | the block is `derived` (a figure description): never evidence of the norm's wording | none |
| `unknown_block` | document or ordinal unknown, no stored blocks, or the document text is incomplete | `reason` |

Exact is tried first; the first occurrence is reported. Normalisation is whitespace only. All work uses `read_blocks`, grouped by document.

## Left to the builder

- Final abbreviation list and its home (a constant in the segmenter module); regex versus token scan.
- Pydantic model names, error wording, HTTP 400 messages for bad selectors.
- Where the post-filters sit inside `build_context` as long as they run before `offset`/`k` slicing and graph expansion is untouched.
- Test layout; new routes added to the pinned read lists on purpose.

## Designer's calls (check these)

1. `force=true` is included (the Governor chose the plan that included it).
2. `segments_only` means "has a document", not a new type system; `total` stays the scope size.
3. `compact` keeps the item's own `summary` and drops only the repeated section/document summaries and bookkeeping keys.
4. `block_text` rebuilds each document once per request; very long documents make that slower, and `k` is already capped at 100.
5. `verify` reports the first occurrence only, and refuses derived blocks even when the quote is present.
6. No separate toc endpoint: `GET /nodes/{id}/blocks?text=false` is it.
