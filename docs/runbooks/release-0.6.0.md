SMOS 0.6.0

No image rebuild is needed: nothing changed in pyproject.toml, Dockerfile, compose.yaml, models/ or smos/launcher.py, and the new files under smos/ are all .py, so the dashboard update works.

Two store migrations run at startup (6 rich block columns, 7 block references). Each writes a copy first (metadata.db.bak-v5, then metadata.db.bak-v6). A failed health check restores the data from before the update. Nothing is removed or renamed, and every existing request and response keeps working: all additions are optional fields, optional parameters or new routes.

What is new

Richer documents (parser side):
- A block can carry a clause, a heading path, a role (normative, example, note, informative), quality flags, and details: a table grid, an equation (LaTeX or MathML), or a figure (a pointer to where it lives in the source, caption and a detailed description; SMOS stores no image). Figure text is marked derived. Hits carry block_clause, block_role, block_quality and block_derived; GET /nodes/{id}/blocks returns everything.
- A block can carry refs ("see 5.2"). SMOS resolves them to blocks of the same document by clause (resolved, ambiguous or unresolved) and returns refs and referenced_by.
- Parser brief: docs/guide/parser-brief-rich-blocks.md.

New endpoints (read-only tokens can use all of them):
- GET /api/v1/nodes/{node_id}/blocks: chosen blocks with exact text (ordinals, or around and radius); text=false lists all blocks, the table of contents.
- POST /api/v1/verify: check up to 200 quotes against the blocks they cite (exact, whitespace_normalized, not_found, derived, unknown_block).
- GET /api/v1/nodes/{node_id}/obligations: sentences with shall, must, muss, soll and similar, with clause, role and exact offsets.
- GET /api/v1/missing-documents: documents that were cited but never ingested, and who cites them.

Query options on /query and /recall (hybrid, repo): dedupe_blocks, segments_only, compact, block_text. dedupe_blocks also works on /requirement-context. Hits now carry rank and rank_score (the order results are sorted by; score stays cosine similarity).

Traceability (from the SYS.2 work): the verifies edge between requirements, cites anchors with a stale marker, edition status of cited norms, and version and deep_link on an item's handle.

Segmentation (changes boundaries, only for documents ingested or changed from now on):
- A sentence is no longer cut after abbreviations such as "e. g." or "z. B.".
- A long block that stays on one topic is cut at sentence ends (segments up to 700 characters), then at line breaks, instead of at fixed 700-character windows that could end anywhere. On a generated corpus this raised the share of segments that start and end on a sentence boundary from 39% to 100% and recall@5 from 0.694 to 0.738.
- POST /api/v1/documents?force=true re-cuts an unchanged document with the current segmenter.

To do by hand after the update
1. Back up first (Settings page, Backup).
2. To get the new segment boundaries and to fill blocks, rich fields and references for existing documents, re-send them. Plain re-sends keep segments and only refresh the blocks and links; add ?force=true to re-cut. A forced re-send changes segment ids and drops segment summaries and links, so send summary and source_links again.
3. Give docs/guide/parser-brief-rich-blocks.md to whoever writes the parser.

Until a document is re-sent, its new block fields, references and block_text are null or empty, and its old segment cuts stay.

Not measured: speed of the new endpoints on a large store, and the effect of the new segmentation on a large real corpus.
