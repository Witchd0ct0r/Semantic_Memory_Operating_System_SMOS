# Rich blocks: tables, equations, figures, clause path — design

Date: 2026-12-11. Status: awaiting Governor approval. Project 1 of 3 from the tool-review triage
(2: retrieval fixes + `verify`, toc, batch blocks; 3: reference edges + obligation index; `match_count` and
cross-lingual retrieval stay parked).

## Intent and why

A requirements-elicitation agent read 23 lifetime requirements from a standard that a custom PDF parser had
ingested. Verbatim retrieval held, but three things blocked real work: formulas arrived garbled (6 files
"needs review"), tables arrived as one flat line with missing cells, and no block carried a clause number, so
every citation needed a manual lookup. Charts could not be represented at all.

The garbling happens in the parser. SMOS cannot repair it. What SMOS can do is give the parser somewhere to
put what a good extraction produces, mark what the parser itself distrusts, and make every block citable by
clause. This design is that contract. A short parser brief (below) states what a parser must emit.

## Goals

- A block can be a `table` with a cell grid, an `equation` with LaTeX/MathML, or a `figure` that points at
  its source location and carries a caption and a detailed description.
- Every block can carry `clause`, `heading_path`, `role` (normative / example / note / informative) and
  parser-set `quality` flags.
- All of it is stored, returned on `/nodes/{id}/text?include=blocks`, `block` reads and on hits (`block_*`),
  and is documented for parser authors.
- Figures are referencible by the database (own block ordinal, searchable) without SMOS storing any image.

## Non-goals and anti-goals

- SMOS does not store, fetch, open or render images or PDFs. `source_ref` is an opaque pointer.
- SMOS does not extract, repair or OCR anything and never calls a model. A flag is the parser's claim.
- No new node types, no new edge types, no new endpoint (Project 2 adds `verify`). The principle "extend
  existing endpoints, no parallel functions" holds.
- Failure if: a parser-written description can be mistaken for a quotation of the source (see `derived`), or an
  existing document or client breaks.

## Constraints

- Offsets, embeddings, segmentation and the verbatim guarantee do not change: `text` stays the searchable,
  verbatim string and block spans are still computed from it ([contract.py](../../../smos/ingest/contract.py)
  `blocks_to_full_text`).
- Every new field is optional; the schema version stays `1.0` and old payloads validate unchanged.
- Table changes need a new numbered store migration (6); migration 5 is not edited.
- Documents ingested before this version have no details until re-sent (as with blocks in 0.5.0).

## Approaches considered

- **A. Extend the block additively (chosen by the Governor).** New block types and optional fields, details in
  the existing block store.
- B. Tables/equations/figures as separate graph nodes linked by edges. More flexible, but new node types,
  retrieval changes and a parallel function; rejected.
- C. Conventions inside `text`/`metadata` only. Cheap but unqueryable and no flags; rejected.

## Design

### Contract (`ContentBlock`)

`block_type` becomes `heading | paragraph | list | table | equation | figure`. New optional fields:

| Field | Type | Meaning |
|---|---|---|
| `clause` | str | Clause or table/figure number as the document prints it, e.g. `11.2.2.1`, `Table 43`, `D.1`. |
| `heading_path` | list[str] | Headings above the block, outermost first. |
| `role` | `normative`/`example`/`note`/`informative` | Parser's classification. |
| `quality` | list[str] | Free-form parser flags; recommended: `formula_garbled`, `table_flattened`, `ocr`, `incomplete`. |
| `derived` | bool | `text` is parser-authored, not source text. Forced `true` for `figure` blocks whose text includes a description. |
| `table` | `{header_rows:int, rows:[[str]]}` | Cell grid; merged cells repeat the value, empty cell is `""`. Only on `table` blocks. |
| `equation` | `{format:"latex"/"mathml", source:str}` | Machine form; `text` is the plain-text fallback. Only on `equation` blocks. |
| `figure` | `{source_ref:{location,page?,region?}, caption?, description}` | Only on `figure` blocks; `description` required, detailed, parser-written. |

`text` rules: always non-empty. For `figure`, `text` = caption (if any) followed by the description, so the
figure is found by search and has a block ordinal; `derived` is set so no tool treats it as a quotation.
For `table` and `equation`, `text` is the parser's rendering of the source and stays verbatim (not derived).
`source_ref.location` is whatever string the parser uses to find the original (path, URL, document id);
`page` is 1-based; `region` is an optional `[x0, y0, x1, y1]` in PDF points. SMOS only stores and returns them.

Validation (`validate_payload`): `table`/`equation`/`figure` details only on the matching block type; table
rows non-empty and rectangular; `figure.description` non-empty; `equation.source` non-empty; `quality` entries
non-empty strings. Violations quarantine the payload like any other, with the block index in the message.

### Storage

Migration 6 adds nullable columns to `document_blocks`: `clause`, `heading_path` (JSON), `role`, `quality`
(JSON), `derived` (0/1) and `details` (JSON, the table/equation/figure object). `save_blocks` takes the richer
tuple; `get_blocks`, `block_containing` and `_block_row` return the new keys. Re-ingest replaces the rows as it
does today. Content hash and idempotency keep depending only on `text`.

### Output

`include=blocks`, `block` reads and `block_*` hit keys ([context_builder.py:61](../../../smos/compression/context_builder.py#L61))
gain `clause`, `heading_path`, `role`, `quality`, `derived`; the `table`/`equation`/`figure` object is returned
on block reads and `include=blocks` only, not on every hit (hits stay small; the full object is one block read
away). `GET /documents` is unchanged. Hits and block reads of `figure` blocks always show `derived: true`.

### Documentation and parser brief

Update `docs/guide/parser-author-guide.md` (new fields, rules, examples for all three types) and
`docs/API.md`, and add `docs/guide/parser-brief-rich-blocks.md`: what a parser must emit per construct
(clause number from the heading it sits under, table grid not flattened text, equation as LaTeX with a text
fallback and `formula_garbled` when unsure, charts as `figure` with a description that states axes, units,
series and the key values it can read). It names the failure patterns from the review generically (no
company or standard names).

## Left to the builder (marked as the designer's calls)

- Exact pydantic models and error wording; JSON key order.
- Whether hits include a `has_details` boolean (suggested, cheap).
- Test layout: contract validation, migration 6 on a populated 0.5.0 store, round-trip through `/ingest`,
  `include=blocks`, `block` read; the existing pinned-shape tests will need updating on purpose.

## Designer's calls (check these)

1. `derived` is forced for figures, optional for other types (parser may set it, e.g. for a reconstructed
   table).
2. Table `text` is required and supplied by the parser; SMOS does not render a grid into text.
3. `quality` and `role` are advisory and unvalidated beyond type; SMOS does not filter on them yet.
4. Hits do not carry the details object, only the scalar fields.
5. No image or file existence check on `source_ref`.
