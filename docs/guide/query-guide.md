# Query guide

How to get passages back out of SMOS. A read-only token is enough for everything on this page except where noted. Real responses are
in [../guide-verification.md](../guide-verification.md); terms in [concepts.md](concepts.md).

## Which endpoint?

| You want | Use |
|---|---|
| The passages most relevant to a question | `POST /api/v1/query` |
| The same, plus neighbouring segments for context | `POST /api/v1/recall` with `strategy: "exact"` |
| Everything stored in a time window | `POST /api/v1/recall` with `strategy: "temporal"` |
| Items carrying a tag | `POST /api/v1/recall` with `strategy: "repo"` and `component` |
| What a stored note was derived from, hop by hop | `POST /api/v1/recall` with `strategy: "chain"` and `seed_id` |
| A whole document or section, byte for byte | `GET /api/v1/nodes/{id}/text` |
| Chosen blocks with exact text, or a document's table of contents | `GET /api/v1/nodes/{node_id}/blocks` |
| Proof that a quote is in the block you cite | `POST /api/v1/verify` |
| What a document links to, or what links to it | `POST /api/v1/graph/query` |
| Evidence for judging a requirement (linked, similar, normative) | `POST /api/v1/requirement-context` |
| A lossless blob you stored | `GET /api/v1/verbatim/{key}` |

All requests: `Authorization: Bearer <token>`, `Content-Type: application/json`.

## `POST /api/v1/query`

```bash
curl -s http://localhost:8765/api/v1/query -H "Authorization: Bearer $SMOS_TOKEN" -H "Content-Type: application/json" \
  -d '{"query": "maximum permitted widget deflection", "k": 3}'
```

| Parameter | Rules |
|---|---|
| `query` | Required; at least 10 characters (shorter returns HTTP 400 `query must be at least 10 characters`). |
| `k` | 1 to 100, default 5 (above 100 returns 422). |
| `tags` | Optional list: keep only items carrying **any** of these tags. A real filter (since 0.5.0): nothing outside the scope is returned. See [Tags](#tags). |
| `tags_all`, `tags_none` | Optional lists: items must carry **all** of / **none** of these tags. All three tag parameters combine with AND. |
| `offset` | Skip this many ranked results to page; `offset + k` must not exceed 1000 (otherwise HTTP 400). |

Real answer (trimmed):

```json
{
  "results": [
    {"id": "6e263a94-...", "content": "2 Limits\n2.1 Deflection\nThe maximum permitted widget deflection shall not exceed two millimetres.\n",
     "summary": null, "section_summary": null, "document_summary": null,
     "score": 0.8096,
     "metadata": {"type": "segment", "tags": "widgets,doctype:standard", "doc_id": "67e53410c17a5649",
                  "ordinal": 1, "char_start": 56, "char_end": 154}}
  ],
  "sources": ["6e263a94-...", "..."],
  "confidence": 0.80,
  "mode": "extractive"
}
```

How to read it:

- `content` is the **exact stored text**. Quote it as is. Never present a paraphrase as a quotation.
- `score` is closeness (higher is closer). Direct hits scored about 0.75 to 0.81 and unrelated text 0.02 to 0.18 in the real run.
  **A query always returns its nearest items**, however weak; apply your own threshold.
- Results are sorted by the fused ranking, not by `score`: each hit carries `rank` (1-based, offset included) and `rank_score` (the fused
  score, descending down the page). `score` stays the cosine similarity, so it can rise and fall inside a page. Graph extras appended
  after the ranked hits have `rank: null`.
- `summary`, `section_summary`, `document_summary` are text a parser supplied for the segment, its section and its document
  (`null` when none, with matching `*_source` fields saying who wrote them).
- `metadata.doc_id` says which document; `ordinal`, `char_start`, `char_end` say where in that document's text. `tags` is a
  comma-joined string: your `domain_tags` plus `doctype:<doc_type>`.
- `sources` repeats the result ids in rank order; `confidence` is an overall figure for the list, not a probability of being right.
- `mode` is `extractive` normally and `uncertain` only when nothing was retrieved at all.

Search combines meaning (embeddings), keywords (BM25) and graph neighbours of the top hit, merged by rank. An exact term, clause
number or identifier is found by the keyword part even when the wording differs.

### Shaping the result

Four optional booleans on `POST /api/v1/query` (and on `POST /api/v1/recall` for the `hybrid` and `repo` strategies). All default to `false`, and
with all of them off the response is exactly what it was before.

| Option | Effect |
|---|---|
| `dedupe_blocks` | One hit per parser block: the best-ranked segment of each block stays, the others are skipped, and the next-ranked blocks fill the page. Hits without a block (plain notes) are never merged. Paging is stable: page 2 never repeats a block of page 1. |
| `segments_only` | Only hits that belong to a document. Plain notes and other items without a `doc_id` are dropped. `total` still counts the whole scope. |
| `compact` | Leaves out what repeats on every hit: `section_summary`, `document_summary` and their `*_source` fields, `summary_source` (all `null`) and the `tier`, `timestamp` and `source_ids` metadata keys. The hit's own `summary`, `score`, `rank`, tags, offsets and every `block_*` key stay. |
| `block_text` | Adds `metadata.block_text`: the exact text of the parser block the segment sits in, so you do not need a second call to read the whole clause (`null` for hits without a block). |

```json
{"query": "brake caliper bolt torque calibration", "k": 5, "tags": ["norm:A"], "dedupe_blocks": true, "compact": true}
```

## Tags

Every segment carries the `domain_tags` of its document plus `doctype:<doc_type>`, as one comma-joined string in `metadata.tags`.
Pass `tags` (any-of), `tags_all` and `tags_none` in the request to scope the search. Matching is exact and case-sensitive
(`norm:MBST` is not `norm:mbst`). The scope is applied before ranking, so a narrow tag still returns up to `k` hits when that many
exist, and nothing outside the scope is returned. The response says how complete it is:

- `total`: the number of stored items eligible under the scope (the whole store when unscoped). **`total <= k` means the response
  holds every eligible item**; otherwise page with `offset`.
- `unknown_tags`: names in `tags` / `tags_all` that no stored item carries (a typo, or a norm not ingested yet). A scope that matches
  nothing returns an empty `results`, never an unfiltered search.

Use `GET /api/v1/tags` to see which tags exist ([below](#listing-documents-and-tags)).

## `POST /api/v1/recall`

Body: `query` (not needed for `temporal`, `chain`, `repo`), `strategy`, `k` (1 to 100; for `chain` the number of hops), `since`,
`until` (ISO-8601, for `temporal`), `seed_id` (for `chain`), `component` (for `repo`). An unknown strategy returns 400
`unknown strategy: magic`.

- `hybrid`: the same search as `/query` (result shape as above).
- `exact`: top segments in `segments`, plus `context` with the neighbouring segments (the segment before and after each hit) so you
  can read a clause with its surroundings. Real run: a query for "serial marking" returned the marking clause in `segments`.
- `temporal`: items stored between `since` and `until`. Hit `metadata` is empty for this strategy.
- `repo`: items whose tags include `component`.
- `chain`: follows links from `seed_id` for `k` hops; empty when the item has no links.

## Listing documents and tags

- `GET /api/v1/documents?system=&tag=&tag=&limit=100&offset=0` lists ingested documents sorted by id: `id`, `external_handle`
  (`system`, `native_id`), `doc_type`, `tags` (your `domain_tags` plus `doctype:<doc_type>`), `segment_count`, `updated_at` and
  `document_hash`. Repeat `tag` to require several (all must be present). `limit` is at most 500; `total` counts every match.
  Documents that are only link targets not ingested yet are not listed.
- `GET /api/v1/tags?prefix=norm:&limit=1000&offset=0` lists every tag with the number of stored items carrying it, sorted by tag
  (`limit` at most 5000; `total` is the number of tags).

Both work with a read-only token.

## Reading a whole document or section

`GET /api/v1/nodes/{id}/text` with a document id (or a section id) returns

```json
{"node_id": "67e53410c17a5649", "text": "1 Scope\nThis standard applies...", "segment_count": 3, "complete": true, "error": null}
```

`text` is the concatenation of the stored blocks, byte for byte; `complete` is `false` with an `error` if segments are missing
(or if the first segment does not start at 0, which would shift every offset). A document also returns `document_hash` and
`char_length`; add `?include=blocks` for the parser's stored blocks. 404 means an unknown id. Use it after a search to read the
surrounding document.

## Where a hit sits in its document

<a id="where-a-hit-sits-in-its-document"></a>

Every segment hit says exactly where it is, so you never have to search for it in the document text:

| Field in `metadata` | Meaning |
|---|---|
| `doc_id`, `ordinal` | The document and the segment's position among its segments. |
| `char_start`, `char_end` | The segment's range in the document text: `text[char_start:char_end]` equals `content`. Offsets are **Unicode code points** (Python string indices), measured on the `text` that `GET /nodes/{doc_id}/text` returns. |
| `block_ordinal`, `block_char_start`, `block_char_end`, `block_type` | The block **you sent** that contains the start of the segment. The blocks tile the text: ordinals run 0, 1, 2, ... with no gap or overlap, and joining `text[start:end]` over all blocks gives the whole text. |
| `block_ordinal_end` | The block containing the last character of the segment. It differs from `block_ordinal` only when the segmenter merged a very short block (under 20 characters, typically a heading) into its neighbour; then the segment spans several of your blocks. |
| `block_clause`, `block_heading_path`, `block_role`, `block_quality`, `block_derived` | What your parser said about that block (see [rich blocks](parser-author-guide.md#rich-blocks)). `block_derived` is `true` for figures: the text is the parser's description, not the source's wording. The table, equation and figure details are not on hits; read them with `GET /api/v1/nodes/{doc_id}/text?include=blocks`, which returns every block with `clause`, `heading_path`, `role`, `quality`, `derived` and `details`. |
| `document_hash` | The version of the document these offsets are valid for. After a changed re-send the hash changes; compare it to detect stale offsets. |

`null` means unknown: the item has no document (a plain note), or the document was ingested before 0.5.0 and has not been sent again
(`block_*` only; the rich fields are also `null` until the document is sent again with them). To read the clause behind a hit, take `text[block_char_start:block_char_end]`. If your parser splits one clause over
several blocks (for example a "(cont.)" sequence), join the consecutive blocks yourself. SMOS does not model clauses.

A segment's stable address is `doc_id` plus `document_hash` plus its offsets. Segment ids are not stable across a changed re-send.

## Reading blocks

`GET /api/v1/nodes/{node_id}/blocks` returns chosen blocks of a document with their exact text, sliced by the server from the stored
text, so the client never has to decode or count offsets. Select blocks with `ordinals=3,4,9` (at most 200) or with `around=5&radius=2`
(radius 0 to 10, default 1). Each block carries `ordinal`, `char_start`, `char_end`, `length`, `block_type`, `text` and what the parser said
about it (`clause`, `heading_path`, `role`, `quality`, `derived`, `details`; see [rich blocks](parser-author-guide.md#rich-blocks)). Ordinals that
are not stored come back in `missing`; a document ingested before blocks were stored returns an empty `blocks` list.

When the parser supplied references, each block also carries `refs` (`label`, `target_clause`, `status` of `resolved`, `ambiguous` or `unresolved`, and
`targets`, the ordinals it resolved to) and `referenced_by` (`ordinal` and `label` of the blocks that point at this one), so a "see 5.2" can be followed
with one more call. Both are empty for documents ingested before references existed.

With `text=false` and no selector the call lists every block without its text, which is the **table of contents** of the document: one row
per block with its clause, type, length and flags. Reading text always needs a selector; the whole text is `GET /api/v1/nodes/{node_id}/text`.
`document_hash` and `complete` are returned as for the text endpoint: if `complete` is false the segments do not yet tile the text and
the slices are not reliable.

## Verifying quotes

`POST /api/v1/verify` checks quotes against the exact text of the blocks they cite, so a citation can be proved instead of trusted.

```json
{"checks": [{"doc_id": "107679fa08840f3c", "ordinal": 12, "quote": "shall not exceed 5 N"}]}
```

One to 200 checks per call; the results come back in the same order, each with `doc_id`, `ordinal`, `document_hash` and a `status`:

| `status` | Meaning |
|---|---|
| `exact` | The quote occurs character for character in the block. `char_start` and `char_end` are its offsets inside the block text (end exclusive), so a citation can point at the exact place. |
| `whitespace_normalized` | It matches only after runs of whitespace (spaces, tabs, line breaks, non-breaking spaces) are collapsed to one space on both sides. The range is in the original block text. This is reported, never silently accepted as exact. |
| `not_found` | Neither matches. |
| `derived` | The block is parser-written text (a figure description), not the source's wording. It is never evidence of what the norm says, even if the quote is in it. |
| `unknown_block` | The document or ordinal is not known, the document has no stored blocks (it was ingested before 0.5.0) or its text is incomplete; `reason` says which. |

Only whitespace is normalised. There is no Unicode compatibility folding: a quote written with mathematical-italic letters does **not** match the
plain letters in the block, which is what keeps a wrong quote from passing. The first occurrence is reported.

## Obligations

`GET /api/v1/nodes/{node_id}/obligations` lists the sentences of a document that state an obligation, so "check every shall" does not mean reading every
chapter. It scans the stored blocks when you ask, so nothing needs re-ingesting when the phrase list changes.

Phrases (whole words, case-insensitive): English `shall`, `must`, `is to be`, `are to be`, `has to`, `have to`; German `muss`, `müssen`, `soll`,
`sollen`, `darf nicht`, `dürfen nicht`, `ist zu`, `sind zu` (the last two can also mean "too", so check the sentence). Headings, equations and
`derived` blocks (parser-written text) are skipped.

Each result has the block `ordinal`, `clause`, `heading_path`, `role`, `block_type`, the exact `sentence`, the `modal` phrase that matched, and
`char_start` / `char_end` inside the block text, so `block_text[char_start:char_end] == sentence`. Parameters: `role` (repeatable; only blocks with that
role, so `role=normative` leaves out examples and notes; blocks with no role are excluded when you use it), `ordinals` (comma-separated blocks),
`limit` (1 to 5000, default 500) and `offset`; `total` counts all. A whole norm is a loop over its documents from `GET /api/v1/documents`. The list is a
coverage aid, not a verdict: confirm the quote with `POST /api/v1/verify` before you cite it.

## Missing documents

`GET /api/v1/missing-documents` lists documents that were **cited but never ingested**: every link target (`cites`, `verifies`, ...) that has no document
yet. Use it before you rely on a norm, and to tell the people who feed SMOS what is still to be ingested.

Parameters: `tag` (repeatable; the citing document must carry all of them, so `tag=norm:ABC` means "cited by something in that norm"), `edge_type`
(only citations of that type), `limit` (1 to 500, default 100) and `offset`. Each row has `external_handle` (`system`, `native_id`), `name`,
`cite_count` and `cited_by`: the citing documents with `doc_id`, `doc_name`, `edge_type` and the `clause` the link carried, if any. The most cited come
first; `total` counts all rows. A document disappears from the list as soon as it is ingested, with no other action.

## Following links

`POST /api/v1/graph/query` with `{"term": "<doc_id>", "max_hops": 2}` (`max_hops` 1 to 6, default 2) returns nodes with `type`
(`memory` for segments, `document`, `section`, `entity`), `name`, `metadata` and `hop`. From a document id you get its segments at
hop 1, documents it links to (or that link to it) at hop 1, and those documents' segments at hop 2. Direction is ignored. A `term`
that is not a stored node id is treated as an entity name (`entity:<term>`); a standard's designation is a document, not an entity, so
derive its `doc_id` with `sha1("system:native_id")[:16]`.

## Evidence for a requirement

`POST /api/v1/requirement-context` gathers evidence for judging a requirement and gives **no verdict**.

```json
{"text": "The widget shall not deflect more than 3 mm.", "normative_tags": ["doctype:standard"]}
```

Give a draft `text`, or a stored item (`doc_id`, or `system` + `native_id`), or both. Optional: `level`, `domain_tags` (peers must share
one), `normative_tags`, `declared_links`, `token_budget` (at least 100, default 4000), `k_per_section` (1 to 50, default 5), `dedupe_blocks` (default false; keeps one normative item per parser block, so one
long clause cannot fill the whole section).
The answer has `linked` (declared links, including `verifies` in both directions), `peers`, `normative` (each item: `doc_id`, `segment_id`, `doc_name`, `text`, `score`, `reason`, `clause`,
`source_kind`, `hops`, `path`, `clipped`; normative items also `anchors` (each with `status` current / stale / unverified), `doc_tags` and
`edition_status`, the document's own `status:<x>` tag read at query time, so a cited edition shows as `superseded` once it is tagged so), `coverage` (counts and `unresolved_links`) and `truncated`. In the real run a draft
requirement about "3 mm" returned the standard's two-millimetre clause first (`reason: "standard match"`, score 0.79).
Normative means `doctype:legal` or `doctype:standard` unless you pass `normative_tags`
([known limits](known-limits-and-roadmap.md#normative-means-doctypelegal-or-doctypestandard)).

## Writing back (needs a read/write token)

- `POST /api/v1/memories` stores a note: `type` (e.g. `doc`, `adr`, `log`, `semantic`), `content` (at least 10 characters), optional
  `tags`, `summary`, `summary_source`; returns `{"id": ...}`.
- `POST /api/v1/memories/derived` stores text you wrote (`kind` `compressed` or `reflection`) linked to `source_ids` that must exist.
- `PUT /api/v1/nodes/{id}/summary` attaches or replaces a summary on a memory, document or section (404 for an unknown id).
- `POST /api/v1/links` creates an edge between two existing ids (`id_a`, `id_b`, `edge_type`); an unknown type returns 400
  `invalid edge_type: bogus`.
- `DELETE /api/v1/memories/{id}` removes one memory with its edges and summary (404 when unknown).
- `POST /api/v1/verbatim` stores exact content (returns a `key`); `GET /api/v1/verbatim/{key}` returns it.

## Recipes

**Find the clause about X in a standard.** `POST /query` with a sentence, `k` 5, take results whose `score` is high and whose
`metadata.tags` contain `doctype:standard`; quote `content` and cite `metadata.doc_id` and the clause number at the start of `content`.

**Read the clause in context.** `POST /recall` with `strategy: "exact"`; read `context`, or `GET /nodes/{doc_id}/text` and cut with
`char_start` / `char_end`.

**Which other standards does this one cite?** `POST /graph/query` from its `doc_id`, `max_hops` 1, keep `type: "document"`.

**Is this requirement consistent with the standards?** `POST /requirement-context`; read `normative` first, then `linked`; decide
yourself (SMOS only gathers).
