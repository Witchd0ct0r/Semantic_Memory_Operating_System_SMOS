# Parser author guide

For anyone (human or agent) writing a program that reads a source and feeds SMOS. You need: the server URL, and a
**read/write token** (see [Getting a token](../API.md#authentication)). Terms are in [concepts.md](concepts.md).

All examples below were produced by a real run; see [../guide-verification.md](../guide-verification.md).

## The flow

1. Read your source and cut it into **blocks** of text.
2. Build the JSON payload (below).
3. `POST /api/v1/documents` with `Authorization: Bearer <token>`.
4. Read the answer: `success` with a `doc_id`, `quarantined` with errors, or an HTTP error.
5. Check it by querying ([query-guide.md](query-guide.md)) and, if you like, `GET /api/v1/nodes/{doc_id}/text`.

## The payload

```json
{
  "external_handle": {"system": "std-pdf", "native_id": "ACME 1000"},
  "doc_name": "ACME 1000 Widgets",
  "blocks": [
    {"block_type": "paragraph", "text": "1 Scope\nThis standard applies to widgets. See ISO 9001.\n"},
    {"block_type": "paragraph", "text": "2.1 Deflection\nThe maximum permitted deflection shall not exceed two millimetres.\n"}
  ],
  "doc_type": "standard",
  "domain_tags": ["widgets"],
  "source_links": [
    {"target_native_id": "ISO 9001", "edge_type": "references", "metadata": {"target_system": "std-pdf"}}
  ],
  "summary": "Optional summary you wrote.",
  "summary_source": "my-parser 1"
}
```

| Field | Rules |
|---|---|
| `external_handle.system`, `.native_id` | Required, not empty. Together they are the document's identity: the same pair always means the same document. |
| `blocks[]` | Required, at least one. `text` must not be empty or only spaces. `block_type` is `heading`, `paragraph`, `list`, `table`, `equation` or `figure`. A `heading` needs `heading_level` 1 to 6. Optional per-block fields are described under [Rich blocks](#rich-blocks). Total text of all blocks: at most 5,000,000 characters. |
| `doc_name` | Optional display name (shown in evidence output). |
| `doc_type` | Optional, free text, e.g. `requirement`, `legal`, `standard`. It becomes the tag `doctype:<doc_type>` on every segment. `legal` and `standard` also mark a document as **normative** evidence for `/requirement-context`. |
| `domain_tags[]` | Optional. A tag must not contain a comma. Use them to scope queries (see [query-guide.md](query-guide.md#tags)). |
| `source_links[]` | Optional links to other documents: see [Links](#links). |
| `metadata{}` | Optional free-form object, kept on the document node (returned by `/graph/query`). Put things SMOS has no field for here, such as a deep link or a source version. |
| `summary`, `summary_source` | Optional caller-written summary of the whole document. |

**Stored and listed:** `external_handle.version` and `.deep_link` (on the document node, returned by `GET /documents` in `external_handle`).
**Accepted but not stored or used:** `external_handle.source_updated_at`, block `source_anchor`,
`schema_version`, `confidence`, `transformer_name`, `transformer_version`, `ingested_at`. They are validated for type only. Keep
anything you need later in `metadata{}`. See [known limits](known-limits-and-roadmap.md#accepted-but-ignored-fields).

## Blocks must end with a newline

SMOS joins block texts with **nothing** in between. Two blocks `"First line."` and `"Second line."` reconstruct to
`First line.Second line.` (verified). End every block text with its own `"\n"` so the stored text is readable and clauses stay apart.

## How blocks become segments

SMOS cuts the joined text into **segments**, the units it embeds and returns:

1. Every block is a candidate segment. Block types and heading levels are not used for cutting.
2. A block longer than **800 characters** is split. SMOS cuts where the topic changes between sentences, and where it does not,
   it packs **whole sentences** up to about 700 characters per segment; a sentence longer than that is cut at line breaks (write one table
   row or list item per line), and only a single line over 700 characters is cut inside. The pieces become several segments and SMOS
   adds a **section** node for that block.
3. A block shorter than **20 characters** is merged into the **previous** segment (a tiny block at the very start is merged into the next one).

Consequences for you:

- **Keep a heading together with its text.** A bare block `"2.2 Marking\n"` (12 characters) is glued to the *end of the previous
  clause's segment*, and the clause it names then starts without its heading (verified in the run). Put the heading line and the
  first paragraph into one block, as `docs/examples/standards_pdf_parser.py` does.
- **One clause, one block** gives one segment per clause up to about 800 characters, which is what a query then returns.
- A heading with no body of its own can travel with the next block (`"2 Limits\n2.1 Deflection\nText...\n"`).
- Sections are **not** derived from headings. Do not rely on `section_count` to reflect your document structure.

## Links

`source_links` connect this document to others. Each link becomes an edge `this document --edge_type--> target document`.

- `edge_type` must be one of: `references`, `depends_on`, `related_to`, `implements`, `contains`, `evolves_into`,
  `generated_from`, `parent_of`, `member_of`, `cites`, `verifies`. Anything else is quarantined.
- The target is identified like any document: `target_native_id` in system `metadata.target_system` (default: this document's own
  system). `metadata` may carry more keys (for example a cited `clause`); they are stored on the edge.
- **`verifies`** points a verification item (for example SYS.2) at the requirement it verifies (SYS.1). Use it between requirements
  only. `/requirement-context` walks it in both directions (`verifies` / `verified by`) and returns the full text of the other item,
  so do not point it at a long norm chapter; cite norms with `cites`.
- **Evidence anchors on `cites`.** An edge is unique per (source, target, edge type): a second link of the same type to the same
  target is silently ignored. To cite several clauses of one document send one `cites` link with
  `metadata.anchors = [{clause, quote, block_ordinal, char_start, char_end}, ...]`. SMOS stamps `target_hash` (the target's content
  hash) on the edge when the target is already ingested; `/requirement-context` then reports each anchor as `current`, `stale` (the
  target was re-sent with different text: re-locate by `clause`, then `quote`) or `unverified` (no hash was recorded, for example
  the target arrived after the link). Block ordinals and offsets belong to SMOS; keep `clause` and `quote` in your own data.
- A link to its own document is rejected.
- **The target need not exist yet.** SMOS creates a placeholder document node with the target's deterministic id, and ingesting the
  target later fills that same node.
- A document's links are **replaced wholesale** each time you re-ingest it.
- **SMOS does not find references in your text.** Over the API no reference detection runs (see
  [known limits](known-limits-and-roadmap.md#adapter-selection)). If clause 4 says "see ISO 26262-6", your parser must read that and
  declare the link.

## Re-ingesting

<a id="re-ingesting"></a>

Posting the same `external_handle` again is an **upsert**: same `doc_id`, the old segments and the document's own edges are replaced,
new segment ids are issued, and nothing of the old text remains. Do this whenever the source changes. Documents other than
this one keep their links *to* it.

**An identical re-send is cheap and keeps ids.** If the text, `domain_tags` and `doc_type` are unchanged, SMOS keeps the stored segments
(so their ids, segment summaries and links stay) and only refreshes the stored blocks, the document record, `source_links` and the
document summary; the response says `"segments_kept": true`. A changed text or changed tags replaces the segments as described above
(`"segments_kept": false`). **Send `summary` on every re-send:** a re-send without one deletes the document's stored summary.

**Re-cutting an unchanged document.** `POST /api/v1/documents?force=true` skips the fast path above and rebuilds the segments with the
current segmenter, for example after the sentence splitter learned not to cut at "e. g.". The segment ids change and segment-level
summaries and links are dropped, exactly as for a changed text, so send `summary` and your links again. The response says `"segments_kept": false`.

**Blocks are stored.** Since 0.5.0 SMOS keeps your blocks (ordinal, character range, `block_type`, and the rich fields below) next to the text, so every hit
tells you which of your blocks it came from. Documents ingested before 0.5.0 have no stored blocks until you send them again (an
identical re-send is enough); their hits show `null` block fields. The text is exactly the concatenation of your `block.text`
values, so the ranges tile it with no gaps and offsets are Unicode code points. See the [query guide](query-guide.md#where-a-hit-sits-in-its-document).

## Rich blocks

Every block may say more about itself. All fields are optional; a payload without them is unchanged. SMOS stores them, returns them,
and never checks them against the source: a flag is your parser's claim. What to emit per construct is in the
[parser brief](parser-brief-rich-blocks.md).

| Field | Meaning |
|---|---|
| `clause` | The number the document prints for this block: `11.2.2.1`, `Table 43`, `D.1`. |
| `heading_path` | Headings above the block, outermost first, e.g. `["D", "D.1"]`. |
| `role` | `normative`, `example`, `note` or `informative`. |
| `quality` | Free-form flags for what you distrust, e.g. `formula_garbled`, `table_flattened`, `ocr`, `incomplete`. No entry may be blank. |
| `derived` | `true` when `text` is something you wrote, not text copied from the source. SMOS forces it to `true` for every `figure`. |
| `table` | Only on `table` blocks: `{"header_rows": 1, "rows": [["Test", "Limit"], ["A", "1"]]}`. Rows must have the same number of cells; repeat the value for merged cells, use `""` for an empty one. |
| `equation` | Only on `equation` blocks: `{"format": "latex" or "mathml", "source": "E = m c^2"}`. |
| `figure` | Only on `figure` blocks, and required there: `{"source_ref": {"location": "...", "page": 7, "region": [x0, y0, x1, y1]}, "caption": "...", "description": "..."}`. `description` must say what the figure shows. |
| `refs` | A list of references the block contains, `[{"label": "see 5.2", "target_clause": "5.2"}]`: the words as printed and the clause they point at (at most 100 per block, neither part blank). See below. |

`text` stays the searchable string and is always required. For a `table` it is your rendering of the table (SMOS does not build it from
the grid), for an `equation` your plain-text fallback, for a `figure` the caption followed by the description, so the figure can be found by
search and cited by its block ordinal. A figure's `text` is yours, not the source's: `derived` tells consumers not to quote it as the norm.
SMOS stores the `source_ref` and never opens it, and stores no image.

**References inside a document.** SMOS does not find "see 5.2" or "Annex E" in your text; you send each one as an entry in the block's `refs`. When the
document is ingested SMOS matches every `target_clause` against the `clause` of the blocks of the **same document**, after collapsing whitespace,
ignoring case and one trailing period (so `"5.2."` and `" 5.2 "` both match a block with clause `5.2`, and `5.2` never matches `5.2.1`). The result is
`resolved` (one block), `ambiguous` (several blocks share the clause) or `unresolved` (none). `GET /api/v1/nodes/{node_id}/blocks` returns each block's
`refs` (with `status` and `targets`, the block ordinals) and `referenced_by` (which blocks point at it). Give your blocks clauses, or nothing can resolve.
A reference to another document is a `source_links` entry (see Links), not a `refs` entry. A re-send replaces the references; documents ingested before
references existed show none until they are sent again.

```json
{"block_type": "figure", "clause": "Figure 3", "text": "Figure 3 Limit curve. Line chart, x time in h, y load in N.\n",
 "figure": {"source_ref": {"location": "file:standard.pdf", "page": 12}, "caption": "Figure 3 Limit curve",
            "description": "Line chart, x time in h, y load in N."}}
```

A payload that breaks these rules (ragged table, `table` details on a paragraph, blank description) is quarantined, and the message names the
block, e.g. `blocks[4]: table rows must all have the same number of cells (at least one)`.

Deleting a whole document is not available through the API in 0.3.x; re-ingest it with changed content instead, or delete single
memories with `DELETE /api/v1/memories/{id}`.

## Quarantine

<a id="quarantine"></a>

A payload that matches the schema but breaks a content rule is **not rejected**. SMOS answers **HTTP 200**:

```json
{"status": "quarantined", "quarantine_key": "ffc57fb0-...", "errors": ["blocks[0]: text must not be empty"]}
```

Real error texts: `blocks[i]: text must not be empty`, `blocks[i]: heading blocks require heading_level in 1..6`,
`source_links[i]: unknown edge_type 'bogus'`, `source_links[i]: link targets its own item`,
`domain_tags[i]: must not contain ','`, `external_handle.system: must not be empty`, `blocks: must contain at least one block`,
`payload: total block text N exceeds max 5000000`.

- **Always check `status`.** A 200 does not mean stored.
- Nothing from the payload is stored as a document; SMOS keeps a copy under `quarantine_key` but offers no endpoint to read it
  back, so keep your own copy and resend after fixing.

A payload that does not match the schema at all (a missing `blocks`, a wrong type) returns **HTTP 422** with FastAPI's
`{"detail": [{"loc": [...], "msg": "..."}]}`. A read-only token gets **403**, a missing or wrong token **401**.

## Big sources

The cap is 5,000,000 characters of block text per document. For anything larger split the source into several documents (for
example one per chapter, with `native_id` such as `ACME 1000/ch3`) and link them with `parent_of` / `member_of` / `references`.
Post documents one at a time; the same document is processed one request at a time, different documents in parallel.

## Pre-flight checklist

- [ ] `system` and `native_id` are stable across runs of your parser (they decide idempotency).
- [ ] Every block ends with `"\n"` and none is empty.
- [ ] Each heading travels with its body.
- [ ] No tag contains a comma; `doc_type` is set (`standard`, `legal`, `requirement`, ...).
- [ ] References in the text are declared in `source_links` with the right `edge_type` and `target_system`.
- [ ] You check `status` in the response, not just the HTTP code.
- [ ] After ingest: `GET /api/v1/nodes/{doc_id}/text` equals your joined blocks, and a query for a sentence you know returns it.

## Worked example: a standards PDF

`docs/examples/standards_pdf_parser.py` reads a **text** PDF of a standard and posts it. It is a teaching example, not a general
PDF parser.

```bash
pip install -r docs/examples/requirements.txt
export SMOS_TOKEN=smos_...            # a read/write token
python docs/examples/standards_pdf_parser.py --pdf acme1000.pdf --system std-pdf \
    --designation "ACME 1000" --name "ACME 1000 Widgets" --tag widgets --url http://localhost:8765
# prints: 3 block(s), 1 link(s)   then   status=success doc_id=... segments=3
```

What it does, in order:

1. `extract_pages`: text per page with `pypdf`; a PDF with no text (a scan) stops with an error and posts nothing. There is no OCR.
2. `strip_furniture`: drops bare page numbers and, for PDFs of 3 or more pages, lines repeated on more than half of the pages
   (running headers and footers).
3. `to_blocks`: lines like `5.2.1 Title` (a number, then a capitalised title, no final full stop) start a clause. A heading and
   the paragraph under it become one block; wrapped lines are joined with a space.
4. `find_references`: designations such as `ISO 26262-6`, `IEC 61508`, `EN 1090`, `DIN 1234` (other than the document's own) become
   `references` links to documents in the same system.
5. `build_payload` and `post_document`: the payload as above, then the POST. `--dry-run` shows block and link counts without posting;
   exit code 0 = stored, 2 = quarantined (errors printed), 1 = any other error.

Its limits, so you know what to improve for a real corpus: headings are guessed from numbering; tables, figures and footnotes are
plain text; hyphenated line breaks are not repaired; reference detection knows only four designation prefixes; a heading-like line
that starts a sentence with a number and a capital ("2 Millimetres is the limit") is taken for a heading.

The example never follows HTTP redirects: it sends your bearer token, and Python would otherwise forward that header to wherever a
redirect points. If SMOS answers with a redirect (for example http to https at a proxy), use the final `--url` instead.
