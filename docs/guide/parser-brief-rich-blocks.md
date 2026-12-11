# Parser brief: clauses, tables, equations and figures

For the author of a parser that turns PDFs into [ingestion payloads](parser-author-guide.md). SMOS cannot repair what the parser loses:
if a formula arrives garbled or a table arrives as one line, it is stored that way. This page says what to emit so that an agent can cite and
use the content. The fields are defined in [rich blocks](parser-author-guide.md#rich-blocks).

## Failures seen in practice

A reviewer reading a long standard through SMOS found:

- every block needed a manual clause lookup, because only an ordinal was stored;
- equations came out as mathematical-italic or unrelated-script glyphs with operands in the wrong order;
- tables came out as one line of cells, with missing cells, swapped term and definition, and empty value columns;
- one block held a whole annex, so a citation pointed at a large block mixing rules, a model and a worked example;
- text cut at "e. g." (a SMOS segmenter issue, not a parser one).

## What to emit

**Clause.** Set `clause` from the heading the block sits under (`11.2.2.1`), or from the label it carries (`Table 43`, `Figure 3`, `D.1`).
Set `heading_path` to the headings above it. Start a new block at each numbered clause, so one block is one citable unit.

**Table.** Send the grid in `table.rows`, one list per row, with `header_rows` set. Repeat a merged cell's value in each cell it covers; use `""`
for a truly empty cell. Put your pipe-table or tab rendering in `text`. If you could not recover the structure, send the flat text,
leave `table` out and add `table_flattened` to `quality`: a missing grid with an honest flag is better than a wrong grid.

**Equation.** Use `block_type: "equation"`, `equation.format: "latex"` (or `mathml`) and the source in `equation.source`. Put a plain-text
reading in `text` (variables and operators in order). When you are not sure the formula is right, add `formula_garbled` to `quality`
and do not guess at the symbols.

**Chart or image.** Use `block_type: "figure"`. `source_ref.location` is whatever lets your system find the original (a path, URL or
document id), plus `page` (1-based) and, if you have it, `region` as `[x0, y0, x1, y1]` in PDF points. `caption` is the printed caption.
`description` is yours and must be detailed: chart type, axes with units, each series, the thresholds and the key values you can read.
SMOS stores no image and cannot look at one, so what is not in the description cannot be searched or used.

**References.** For every "see 5.2", "as per Annex E" or "Table B.1.1" in a block, add `refs: [{"label": "see 5.2", "target_clause": "5.2"}]` with the
clause written as the document prints it. SMOS resolves it against the clauses you gave the other blocks of the same document, so the references are
only as good as those clauses. A reference to another document is a `source_links` entry.

**Role.** Mark worked examples `example`, notes `note`, informative annexes `informative`, rules `normative`. Do not put an example and
the rule it illustrates into one block.

**Quality.** Add a flag whenever you doubt a block (`formula_garbled`, `table_flattened`, `ocr`, `incomplete`). Consumers can then check the
source before building on a value.

## Check before you send

- Every table with a grid has the same number of cells in every row.
- Every figure has a non-empty `description` and a `source_ref.location`.
- `text` is never empty, and for non-figures it is the source's own wording.
