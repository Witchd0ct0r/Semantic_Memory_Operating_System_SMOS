from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from smos.api.deps import require_write
from smos.api.models import (
    DerivedMemoryIn,
    GraphQueryIn,
    LinkIn,
    MemoryIn,
    QueryIn,
    RecallIn,
    RequirementContextIn,
    SummaryIn,
    VerbatimIn,
    VerifyIn,
)
from smos.ingest.contract import IngestionPayload
from smos.memory.block_reader import read_blocks
from smos.memory.exact_retrieval import reconstruct
from smos.memory.obligations import find_obligations
from smos.memory.recall_engine import recall
from smos.memory.requirement_context import requirement_context
from smos.memory.schemas import MemoryObject, RetrievedContext
from smos.memory.verify import verify_quotes
from smos.tools.agent_primitives import compress, forget, link, reflect
from smos.tools.ingest_tools import do_ingest_document_schema
from smos.tools.semantic_tools import _MIN_INPUT_CHARS, graph_query, semantic_query

# Two routers make the privilege split explicit. `read` serves any valid token; `write` also
# requires a read/write token. tests/test_api_scopes.py pins the exact list of write operations.
read = APIRouter(prefix="/api/v1")
write = APIRouter(prefix="/api/v1", dependencies=[Depends(require_write)])

_RW_NOTE = " Requires a read/write token."


def _store(request: Request):
    return request.app.state.store


_MAX_WINDOW = 1000  # offset + k


def _check_page(k: int, offset: int) -> None:
    if offset + k > _MAX_WINDOW:
        raise HTTPException(400, f"offset + k must not exceed {_MAX_WINDOW} (got {offset + k})")


def _too_short(text: str) -> bool:
    return not text or len(text.strip()) < _MIN_INPUT_CHARS


@write.post(
    "/memories",
    summary="Store a memory",
    description=(
        "Store exact text as a memory and get its id. Optionally attach a summary you wrote "
        "(SMOS never generates summaries). Use type 'semantic' for durable facts and 'episodic' "
        "for events; tags scope later queries."
    ),
)
def post_memory(body: MemoryIn, request: Request) -> dict:
    if _too_short(body.content):
        raise HTTPException(400, f"content must be at least {_MIN_INPUT_CHARS} characters")
    store = _store(request)
    memory_id = store.store(MemoryObject(
        type=body.type, content=body.content, timestamp=datetime.utcnow(), tags=body.tags,
    ))
    if body.summary:
        store.set_summary(memory_id, body.summary, body.summary_source or "")
    return {"id": memory_id}


@write.delete(
    "/memories/{id}",
    summary="Delete a memory",
    description="Delete a memory, its graph edges and its stored summary. 404 when the id does not exist.",
)
def delete_memory(id: str, request: Request) -> dict:
    if not forget(id, _store(request)):
        raise HTTPException(404, "memory not found")
    return {"deleted": id}


@write.post(
    "/memories/derived",
    summary="Store text you derived from existing memories",
    description=(
        "Record a merged summary ('compressed') or a reasoning note ('reflection') that YOU wrote "
        "from existing memories. SMOS stores your text verbatim and links it to every source id "
        "(generated_from edges). All source ids must exist, otherwise 400."
    ),
)
def post_derived(body: DerivedMemoryIn, request: Request) -> dict:
    fn = compress if body.kind == "compressed" else reflect
    new_id = fn(body.text, body.source_ids, _store(request))
    if not new_id:
        raise HTTPException(400, "text too short, no sources, or a source id does not exist")
    return {"id": new_id}


@read.post(
    "/query",
    response_model=RetrievedContext,
    summary="Semantic search over stored memories",
    description=(
        "Hybrid (vector + keyword + graph) search. Returns ranked exact text with any stored "
        "summary beside it ('summary' is null when none was supplied) and an overall confidence. "
        "Nothing is synthesized. tags / tags_all / tags_none restrict the search (ANDed, exact, "
        "case-sensitive); nothing outside the scope is returned and an empty scope returns an empty "
        "list with unknown_tags naming tags no item carries. 'total' is the number of eligible items: "
        "total <= k means this response holds all of them. 'offset' pages (offset + k <= 1000). Optional shaping: "
        "dedupe_blocks (one hit per parser block), segments_only (document segments only), compact (no repeated "
        "section/document summaries or bookkeeping metadata), block_text (metadata.block_text: the whole block)."
    ),
)
def post_query(body: QueryIn, request: Request) -> dict:
    if _too_short(body.query):
        raise HTTPException(400, f"query must be at least {_MIN_INPUT_CHARS} characters")
    _check_page(body.k, body.offset)
    return semantic_query(
        body.query, body.k, _store(request), tags=body.tags or None,
        tags_all=body.tags_all or None, tags_none=body.tags_none or None, offset=body.offset,
        dedupe_blocks=body.dedupe_blocks, segments_only=body.segments_only,
        compact=body.compact, block_text=body.block_text,
    )


@read.post(
    "/recall",
    summary="Retrieve with an explicit strategy",
    description=(
        "strategy 'hybrid' (default) and 'repo' behave like /query; 'exact' returns verbatim "
        "segments plus their neighbours; 'temporal' filters by since/until then ranks; 'chain' "
        "follows evolves_into/related_to edges from seed_id (k is the hop depth)."
    ),
)
def post_recall(body: RecallIn, request: Request) -> dict:
    _check_page(body.k, body.offset)
    result = recall(body.query, body.strategy, body.k, body.since, body.until,
                    body.seed_id, body.component, _store(request),
                    tags=body.tags or None, tags_all=body.tags_all or None,
                    tags_none=body.tags_none or None, offset=body.offset,
                    dedupe_blocks=body.dedupe_blocks, segments_only=body.segments_only,
                    compact=body.compact, block_text=body.block_text)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return result


@read.post(
    "/graph/query",
    summary="Traverse the memory graph",
    description=(
        "Walk the graph from an entity name or an exact node id up to max_hops. "
        "Returns the connected nodes with their hop distance."
    ),
)
def post_graph_query(body: GraphQueryIn, request: Request) -> dict:
    result = graph_query(body.term, _store(request), max_hops=body.max_hops)
    if result.get("status") == "skipped":
        raise HTTPException(400, "term must not be empty")
    return result


@write.post(
    "/links",
    summary="Create a graph edge between two nodes",
    description="Create an explicit typed edge between two existing node ids. 400 on an unknown edge type or id.",
)
def post_link(body: LinkIn, request: Request) -> dict:
    result = link(body.id_a, body.id_b, body.edge_type, _store(request))
    if not result["success"]:
        raise HTTPException(400, result["error"])
    return result


@read.get(
    "/nodes/{node_id}/text",
    summary="Reconstruct the exact text of a document or section",
    description=(
        "Rebuild the byte-exact original text under a document or section node id "
        "(the doc_id returned by /documents, or '<doc_id>:section:<n>'). "
        "'complete' is false if segments have a gap or the first segment does not start at 0. "
        "A document also returns 'document_hash' (the version its offsets are valid for) and 'char_length'; "
        "offsets are Unicode code points into this 'text'. include=blocks adds the parser's stored blocks "
        "(ordinal, char_start, char_end, block_type, plus, for documents sent with rich fields, clause, heading_path, role, quality, derived and the "
        "table/equation/figure details) for documents ingested since 0.5.0."
    ),
)
def get_node_text(node_id: str, request: Request, include: str = "") -> dict:
    result = reconstruct(_store(request), node_id, include_blocks="blocks" in include.split(","))
    if result.get("error"):
        raise HTTPException(404, result["error"])
    return result


@read.post(
    "/verify",
    summary="Check quotes against the exact text of the blocks they cite",
    description=(
        "Up to 200 checks {doc_id, ordinal, quote}. Each result has a status: 'exact' (the quote is in the block "
        "character for character; char_start/char_end are offsets inside the block text), 'whitespace_normalized' "
        "(it matches only after runs of whitespace are collapsed; the range is in the original block text), "
        "'not_found', 'derived' (the block is parser-written text such as a figure description, never evidence of "
        "the source's wording) or 'unknown_block' (with a reason). Only whitespace is normalised, nothing else. "
        "Results come back in input order."
    ),
)
def post_verify(body: VerifyIn, request: Request) -> dict:
    return {"results": verify_quotes(_store(request), [c.model_dump() for c in body.checks])}


_MAX_BLOCKS_PER_READ = 200
_MAX_AROUND_RADIUS = 10


def _parse_ordinals(raw: str) -> list[int]:
    """'3,4,9' -> [3, 4, 9]; 400 for anything that is not comma-separated non-negative integers."""
    try:
        values = [int(part) for part in raw.split(",") if part.strip() != ""]
    except ValueError:
        raise HTTPException(400, "ordinals must be comma-separated integers")
    if not values or any(v < 0 for v in values):
        raise HTTPException(400, "ordinals must be non-negative integers")
    return values


@read.get(
    "/nodes/{node_id}/blocks",
    summary="Read chosen blocks of a document, or list all of them",
    description=(
        "Blocks of a document node with their exact text and what the parser said about them (clause, heading_path, "
        "role, quality, derived, details). Select with 'ordinals' (comma-separated, at most 200) or with 'around' "
        "plus 'radius' (0 to 10, default 1); ordinals that are not stored are listed in 'missing'. With text=false "
        "and no selector every block is listed without its text: that is the table of contents (each block has "
        "'length'). Text reads need a selector; the whole text is GET /nodes/{id}/text. A document ingested before "
        "blocks were stored returns an empty list; 'complete' false means its segments do not yet tile the text."
    ),
)
def get_node_blocks(
    node_id: str,
    request: Request,
    ordinals: str = "",
    around: int | None = None,
    radius: int = 1,
    text: bool = True,
) -> dict:
    if ordinals and around is not None:
        raise HTTPException(400, "give either ordinals or around, not both")
    selected: list[int] | None = None
    if ordinals:
        selected = _parse_ordinals(ordinals)
    elif around is not None:
        if around < 0 or not 0 <= radius <= _MAX_AROUND_RADIUS:
            raise HTTPException(400, f"around must be >= 0 and radius between 0 and {_MAX_AROUND_RADIUS}")
        selected = list(range(max(0, around - radius), around + radius + 1))
    if selected is None and text:
        raise HTTPException(400, "reading text needs ordinals or around; use text=false to list all blocks, "
                                 "or GET /nodes/{id}/text for the whole text")
    if selected is not None and len(selected) > _MAX_BLOCKS_PER_READ:
        raise HTTPException(400, f"at most {_MAX_BLOCKS_PER_READ} blocks per request")
    result = read_blocks(_store(request), node_id, selected, with_text=text)
    if result is None:
        raise HTTPException(404, "node not found, or not a document node")
    return result


@read.get(
    "/nodes/{node_id}/obligations",
    summary="List the obligation sentences of a document",
    description=(
        "Sentences of a document's stored blocks that contain an obligation phrase: shall, must, is/are to be, has/have to; "
        "muss, müssen, soll, sollen, darf nicht, dürfen nicht, ist zu, sind zu (whole words, case-insensitive). Each result "
        "has the block 'ordinal', 'clause', 'heading_path', 'role', 'block_type', the exact 'sentence', the 'modal' phrase "
        "matched and 'char_start'/'char_end' inside the block text. Headings, equations and derived (parser-written) blocks "
        "are skipped. 'role' (repeatable) keeps only blocks with that role, 'ordinals' only those blocks. Pages with "
        "limit (<= 5000) and offset; 'total' counts all. Computed when asked from the stored blocks."
    ),
)
def get_node_obligations(
    node_id: str,
    request: Request,
    role: list[str] = Query(default=[]),
    ordinals: str = "",
    limit: int = Query(default=500, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
) -> dict:
    selected = _parse_ordinals(ordinals) if ordinals else None
    result = find_obligations(_store(request), node_id, roles=role or None, ordinals=selected, limit=limit, offset=offset)
    if result is None:
        raise HTTPException(404, "node not found, or not a document node")
    return result


@write.put(
    "/nodes/{node_id}/summary",
    summary="Attach or replace a summary on any node",
    description=(
        "Attach a summary you wrote to a memory, document or section id. "
        "Replaces an earlier one. 404 when the id is unknown."
    ),
)
def put_node_summary(node_id: str, body: SummaryIn, request: Request) -> dict:
    store = _store(request)
    if store.graph.get_node(node_id) is None and store.get_by_uuid(node_id) is None:
        raise HTTPException(404, "node not found")
    store.set_summary(node_id, body.summary, body.source)
    return {"ok": True}


@write.post(
    "/documents",
    summary="Ingest a structured document",
    description=(
        "Ingest a document that a parser converted to the ingestion contract (blocks, "
        "external_handle, optional source_links, domain_tags, doc_type and summary). "
        "Re-sending the same external_handle is an idempotent upsert. A payload that parses "
        "but breaks content rules is quarantined: status 'quarantined' with the error list, "
        "HTTP 200, so the parser can inspect and resend. force=true rebuilds an unchanged document with the "
        "current segmenter: segment ids change and segment summaries and links are dropped."
    ),
)
def post_document(body: IngestionPayload, request: Request, force: bool = False) -> dict:
    return do_ingest_document_schema(body, _store(request), force=force)


@read.get(
    "/documents",
    summary="List ingested documents",
    description=(
        "One row per ingested document (id, external_handle, doc_type, tags, segment_count, updated_at, "
        "document_hash), sorted by id. Filter by source 'system' and by 'tag' (repeat the parameter; all "
        "must be present). 'tags' are the document's domain_tags plus doctype:<type>. Pages with limit "
        "(<= 500) and offset; 'total' counts all matches."
    ),
)
def get_documents(
    request: Request,
    system: str = "",
    tag: list[str] = Query(default=[]),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    total, documents = _store(request).list_documents(system=system, tags=tuple(tag), limit=limit, offset=offset)
    return {"total": total, "documents": documents}


@read.get(
    "/missing-documents",
    summary="List documents that were cited but never ingested",
    description=(
        "Link targets (cites, verifies, ...) that have no document yet: one row per missing document with its external "
        "handle, 'cite_count' and 'cited_by' (the citing documents with the edge type and, when the link carried one, the "
        "clause). Most cited first. 'tag' (repeatable, all must be on the citing document) and 'edge_type' narrow which "
        "citations count; a row with none left is dropped. Pages with limit (<= 500) and offset; 'total' counts all rows. "
        "A document stops being listed as soon as it is ingested."
    ),
)
def get_missing_documents(
    request: Request,
    tag: list[str] = Query(default=[]),
    edge_type: str = "",
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    total, documents = _store(request).list_missing_documents(
        tags=tuple(tag), edge_type=edge_type, limit=limit, offset=offset)
    return {"total": total, "documents": documents}


@read.get(
    "/tags",
    summary="List tags with item counts",
    description=(
        "Every tag carried by stored items with the number of items, sorted by tag. 'prefix' keeps tags "
        "starting with it (e.g. norm:). Pages with limit (<= 5000) and offset; 'total' counts the tags."
    ),
)
def get_tags(
    request: Request,
    prefix: str = "",
    limit: int = Query(default=1000, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
) -> dict:
    total, tags = _store(request).tag_counts(prefix=prefix, limit=limit, offset=offset)
    return {"total": total, "tags": tags}


@read.post(
    "/requirement-context",
    summary="Gather evidence for judging a requirement",
    description=(
        "Give a draft 'text', a stored item (doc_id, or system + native_id), or both. Returns "
        "linked items (<= 2 hops), similar items, relevant legal/standard clauses and coverage "
        "facts, all as exact stored text. SMOS gathers evidence only; it gives no verdict."
    ),
)
def post_requirement_context(body: RequirementContextIn, request: Request) -> dict:
    result = requirement_context(
        _store(request), text=body.text, doc_id=body.doc_id, system=body.system,
        native_id=body.native_id, level=body.level, domain_tags=body.domain_tags,
        normative_tags=body.normative_tags, declared_links=body.declared_links or None,
        token_budget=body.token_budget, k_per_section=body.k_per_section,
        dedupe_blocks=body.dedupe_blocks,
    )
    if "error" in result:
        status = 404 if result["error"].startswith("no ingested item") else 400
        raise HTTPException(status, result["error"])
    return result


@write.post(
    "/verbatim",
    summary="Store content losslessly under a key",
    description="Keep exact bytes (code, diffs, structured data) and get a retrieval key. Not searchable.",
)
def post_verbatim(body: VerbatimIn, request: Request) -> dict:
    return {"key": _store(request).store_verbatim(body.content, label=body.label)}


@read.get(
    "/verbatim/{key}",
    summary="Retrieve verbatim content by key",
    description="Return content stored with POST /verbatim. 404 when the key is unknown.",
)
def get_verbatim(key: str, request: Request) -> dict:
    result = _store(request).retrieve_verbatim(key)
    if result is None:
        raise HTTPException(404, "key not found")
    return result


for _route in write.routes:
    _route.description = (_route.description or "") + _RW_NOTE
