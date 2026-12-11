# Retrieval fixes, block reads and verify — verification record (2026-12-11)

Design `docs/superpowers/specs/2026-12-11-retrieval-fixes-and-verify-design.md`, plan `docs/superpowers/plans/2026-12-11-retrieval-fixes-and-verify.md`.

## Suite

`pytest tests/ -q`: **1275 passed** (1237 before this project).

## Real server

Script `docs/runbooks/scripts/e2e_retrieval_verify.py` (fresh store, bundled embedding model, no network, server always stopped; no listener
remained on the port afterwards). Result: **19/19 checks passed**.

| Area | Checks |
|---|---|
| Segmenter guard | A document whose sentences contain "e. g." and "z. B.": none of its 11 segments ends on an abbreviation. |
| `force` | An identical re-send keeps the segment ids; `?force=true` returns `segments_kept: false` with all-new ids. |
| `GET /nodes/{id}/blocks` | `ordinals` returns the exact block text with `complete: true`; `around=2&radius=1` gives blocks 1..3; `text=false` lists all five blocks with clause and length and no text; text without a selector is 400; no token is 401; a read-only token can read. |
| Query options | `dedupe_blocks` gives distinct blocks where the plain query repeats one; `compact` blanks `document_summary` and drops `tier`; `block_text` returns the whole block; `segments_only` drops a plain note; `/requirement-context` accepts `dedupe_blocks`. |
| `POST /verify` | One call returns, in order, `exact`, `whitespace_normalized`, `not_found`, `derived` (figure description), and two `unknown_block`; the reported ranges point at the quote in the original block text; no token is 401. |

## Finding: sentence-aligned cuts only where the text changes topic

The first real-server run failed one check: a segment ended on "Verwenden Sie z.". The cause is not the abbreviation guard. The segmenter
cuts at sentence boundaries only where adjacent sentences are dissimilar (a similarity valley). A long block whose sentences all talk
about the same thing has no valley, the semantic step returns one chunk, and the segmenter falls back to fixed 700-character windows
(`smos/ingest/segmenter.py`, `_fixed_size_split`), which cut anywhere, including after "z." or in the middle of a word. Confirmed directly:
30 identical sentences give one semantic chunk, while 4 alternating-topic stretches give 4 sentence-aligned chunks of 576 to 626 characters.
The final script uses topic-changing text for the guard check and says so in a comment.

Consequence: the abbreviation guard fixes the sentence-aligned path, but coherent long norm text (the common case) can still produce
hits cut mid-sentence by the fixed-window fallback. `block_text` returns the whole block and removes the practical problem for a reader, and
`dedupe_blocks` keeps the pieces from filling `k`, but the cuts remain. A fix (pack whole sentences up to 800 characters before falling back to
fixed windows) would change the segment boundaries of every long coherent block and was outside the approved design. It needs its own
decision and a retrieval-quality check.

## Review (inline)

Whole-branch self-read: no defect found in the new code beyond the finding above. Notes: `verify` and `block_text` rebuild a document's text
per request (one rebuild per distinct document), so a call spanning many large documents is slower; `compact` leaves the nulled summary keys in
the response (shape stays stable). `block_reader` is imported lazily in `context_builder` because it depends on `exact_retrieval`, which imports it.

## Not verified

- Latency of `block_text` and `verify` on a large store.
- Retrieval quality after the abbreviation guard (segment boundaries change for new or changed documents; no benchmark was run).
