# SMOS — Semantic Memory Operating System

A self-hosted store that keeps documents **exactly** and retrieves them by meaning
(vector + keyword + graph), over an authenticated HTTP API. SMOS never generates text:
a parser or agent supplies any summaries, and SMOS returns them beside the exact source
text.

It is built for corpora such as requirements, standards and regulations, where a local
agent needs the *right* passages (with their links and citations) rather than a paraphrase.

## What it does

- **Exact storage and retrieval.** Segments keep their original text; `GET /nodes/{id}/text`
  rebuilds a document byte for byte.
- **Hybrid search.** Local embeddings (sentence-transformers + FAISS), BM25 keyword search
  and Reciprocal Rank Fusion, plus graph expansion over references.
- **A typed graph.** Documents, sections, segments and the links parsers declare
  (`depends_on`, `parent_of`, `cites`, …).
- **Requirement evidence.** `POST /requirement-context` gathers linked items, similar items,
  relevant standard clauses and coverage facts for a requirement. It gives no verdict.
- **Structure the parser can state.** A block can carry its clause, heading path, role
  (normative, example, note), quality flags, a table grid, an equation, a figure (a pointer to
  where it lives in the source plus a described summary: no image is stored) and references to
  other clauses. SMOS stores them, returns them, and never extracts or repairs anything itself.
- **Reading and proving.** `GET /nodes/{id}/blocks` returns chosen blocks with their exact text
  (and, without text, a table of contents); `POST /verify` checks quotes against the blocks they
  cite (`exact`, `whitespace_normalized`, `not_found`, `derived`).
- **Coverage aids.** `GET /nodes/{id}/obligations` lists the shall / must / muss / soll sentences of
  a document; `GET /missing-documents` lists what was cited but never ingested.
- **Shaped results.** `dedupe_blocks`, `segments_only`, `compact` and `block_text` on `/query` and
  `/recall` keep hits short and one-per-block.
- **Caller-supplied summaries.** Send them with the document or attach them later to any node.
- **Token authentication.** Tokens are issued through one-time invitation links; the
  admin dashboard shows each token's usage.

## Run it in Docker (Debian server)

See [docs/INSTALL.md](docs/INSTALL.md): `cp .env.example .env`, edit it, `docker compose build`,
`docker compose up -d`. The embedding model is bundled, so no Hugging Face access is needed.

## Quick start (development)

```bash
pip install -e ".[dev]"
export SMOS_DATA_DIR=./data SMOS_ADMIN_USER=admin SMOS_ADMIN_PASSWORD='choose-one'
smos-server                      # serves http://localhost:8765
```

1. Open `http://localhost:8765/admin/login` and log in.
2. Under **Access**, create an invitation and send the link to the user.
3. The user opens the link, presses **Create token** and saves the token.
4. Call the API:

```bash
curl -s http://localhost:8765/api/v1/query \
  -H "Authorization: Bearer $SMOS_TOKEN" -H "Content-Type: application/json" \
  -d '{"query": "radiated emissions limits", "k": 5}'
```

The machine-readable API description is at `/api/v1/openapi.json` (needs a token or an
admin session). Start with the [guide](docs/guide/README.md); the endpoint summary is
[docs/API.md](docs/API.md); the internals are in [ARCHITECTURE.md](ARCHITECTURE.md).

## Status

SMOS 0.6 is a standalone service: no built-in AI and no MCP server, Docker packaging, a metrics
dashboard, a benchmark page, backup and pentest mode, and self-update from GitHub Releases are done.
Since 0.5 it also has scoped retrieval and listings, and since 0.6 rich blocks, block reads, quote
verification, obligations and missing-document reports, and segments that end at sentence ends
instead of at fixed windows. The guide for parser authors, agents and people reporting problems is
in [docs/guide/](docs/guide/README.md); parser authors start with the
[parser brief](docs/guide/parser-brief-rich-blocks.md). Project state and next steps:
[docs/HANDOFF.md](docs/HANDOFF.md).

## Tests

```bash
pytest tests/ -q
```
