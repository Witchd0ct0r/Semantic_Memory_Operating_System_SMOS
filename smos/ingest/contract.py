from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from smos.ingest.adapters.base import DomainAdapter
from smos.ingest.adapters.registry import all_edge_types
from smos.memory.vector_store import VectorStore


class ExternalHandle(BaseModel):
    system: str
    native_id: str
    deep_link: Optional[str] = None
    version: Optional[str] = None
    source_updated_at: Optional[datetime] = None


class SourceRef(BaseModel):
    """Opaque pointer to where a figure lives in the original. SMOS stores it and never opens it."""
    location: str
    page: Optional[int] = None
    region: Optional[list[float]] = None


class TableDetail(BaseModel):
    header_rows: int = 0
    rows: list[list[str]]


class EquationDetail(BaseModel):
    format: Literal["latex", "mathml"]
    source: str


class FigureDetail(BaseModel):
    source_ref: SourceRef
    caption: Optional[str] = None
    description: str


class BlockRef(BaseModel):
    """A reference the parser found in a block ("see 5.2", "Annex E"): the words as printed and the clause they point at."""
    label: str
    target_clause: str


class ContentBlock(BaseModel):
    block_type: Literal["heading", "paragraph", "list", "table", "equation", "figure"]
    text: str
    heading_level: Optional[int] = None
    source_anchor: Optional[str] = None
    clause: Optional[str] = None
    heading_path: list[str] = Field(default_factory=list)
    role: Optional[Literal["normative", "example", "note", "informative"]] = None
    quality: list[str] = Field(default_factory=list)
    derived: bool = False
    table: Optional[TableDetail] = None
    equation: Optional[EquationDetail] = None
    figure: Optional[FigureDetail] = None
    refs: list[BlockRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _figure_text_is_parser_authored(self) -> "ContentBlock":
        if self.block_type == "figure":
            self.derived = True
        return self


class SourceLink(BaseModel):
    target_native_id: str
    edge_type: str
    metadata: dict = Field(default_factory=dict)


class IngestionPayload(BaseModel):
    schema_version: str = "1.0"
    external_handle: ExternalHandle
    doc_name: Optional[str] = None
    blocks: list[ContentBlock]
    doc_type: Optional[str] = None
    domain_tags: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    source_links: list[SourceLink] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    transformer_name: Optional[str] = None
    transformer_version: Optional[str] = None
    summary: Optional[str] = Field(
        default=None,
        description="Caller-written summary of the whole document. SMOS stores it and returns it "
                    "next to the exact text; it never generates or alters it.",
    )
    summary_source: Optional[str] = Field(
        default=None, description="Free-form name/version of whatever produced the summary."
    )
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def derive_doc_id(system: str, native_id: str) -> str:
    """Deterministic id from system+native_id — re-ingesting the same source
    document always resolves to the same doc_id (idempotent upsert key)."""
    return hashlib.sha1(f"{system}:{native_id}".encode("utf-8")).hexdigest()[:16]


def content_hash(full_text: str) -> str:
    return hashlib.sha1(full_text.encode("utf-8")).hexdigest()


_MAX_PAYLOAD_CHARS = 5_000_000
_MAX_REFS_PER_BLOCK = 100


def _block_chars(block: ContentBlock) -> int:
    """Characters a block contributes to the payload cap: its text plus every rich field that carries text."""
    total = len(block.text) + len(block.clause or "") + sum(len(h) for h in block.heading_path)
    total += sum(len(q) for q in block.quality)
    total += sum(len(ref.label) + len(ref.target_clause) for ref in block.refs)
    if block.table is not None:
        total += sum(len(cell) for row in block.table.rows for cell in row)
    if block.equation is not None:
        total += len(block.equation.source)
    if block.figure is not None:
        total += len(block.figure.description) + len(block.figure.caption or "") + len(block.figure.source_ref.location)
    return total


def _validate_rich_fields(i: int, block: ContentBlock) -> list[str]:
    errors: list[str] = []
    for name in ("table", "equation", "figure"):
        if getattr(block, name) is not None and block.block_type != name:
            errors.append(f"blocks[{i}]: {name} details are only allowed on {name} blocks")
    if any(not entry.strip() for entry in block.quality):
        errors.append(f"blocks[{i}]: quality entries must not be blank")
    if len(block.refs) > _MAX_REFS_PER_BLOCK:
        errors.append(f"blocks[{i}]: at most {_MAX_REFS_PER_BLOCK} refs per block")
    if any(not ref.label.strip() or not ref.target_clause.strip() for ref in block.refs):
        errors.append(f"blocks[{i}]: refs need a non-blank label and target_clause")

    if block.table is not None and block.block_type == "table":
        rows = block.table.rows
        if not rows:
            errors.append(f"blocks[{i}]: table rows must not be empty")
        elif len({len(row) for row in rows}) != 1 or not rows[0]:
            errors.append(f"blocks[{i}]: table rows must all have the same number of cells (at least one)")
        if not 0 <= block.table.header_rows <= len(rows):
            errors.append(f"blocks[{i}]: table header_rows must be between 0 and the number of rows")

    if block.equation is not None and block.block_type == "equation" and not block.equation.source.strip():
        errors.append(f"blocks[{i}]: equation.source must not be blank")

    if block.block_type == "figure":
        if block.figure is None:
            errors.append(f"blocks[{i}]: figure blocks require figure details")
        else:
            if not block.figure.description.strip():
                errors.append(f"blocks[{i}]: figure.description must not be blank")
            ref = block.figure.source_ref
            if not ref.location.strip():
                errors.append(f"blocks[{i}]: figure.source_ref.location must not be blank")
            if ref.page is not None and ref.page < 1:
                errors.append(f"blocks[{i}]: figure.source_ref.page must be 1 or more")
            if ref.region is not None and len(ref.region) != 4:
                errors.append(f"blocks[{i}]: figure.source_ref.region must be four numbers [x0, y0, x1, y1]")
    return errors


def validate_payload(payload: IngestionPayload) -> list[str]:
    errors: list[str] = []

    if not payload.blocks:
        errors.append("blocks: must contain at least one block")

    for i, block in enumerate(payload.blocks):
        if not block.text.strip():
            errors.append(f"blocks[{i}]: text must not be empty")
        errors.extend(_validate_rich_fields(i, block))
        if block.block_type == "heading":
            if block.heading_level is None or not (1 <= block.heading_level <= 6):
                errors.append(f"blocks[{i}]: heading blocks require heading_level in 1..6")

    if not payload.external_handle.system.strip():
        errors.append("external_handle.system: must not be empty")
    if not payload.external_handle.native_id.strip():
        errors.append("external_handle.native_id: must not be empty")

    valid_edge_types = all_edge_types()
    own_system = payload.external_handle.system
    own_native_id = payload.external_handle.native_id
    for i, link in enumerate(payload.source_links):
        if link.edge_type not in valid_edge_types:
            errors.append(f"source_links[{i}]: unknown edge_type '{link.edge_type}'")
        target_system = link.metadata.get("target_system") or own_system
        if target_system == own_system and link.target_native_id == own_native_id:
            errors.append(f"source_links[{i}]: link targets its own item")

    for i, tag in enumerate(payload.domain_tags):
        if "," in tag:
            errors.append(f"domain_tags[{i}]: must not contain ','")

    total_chars = sum(_block_chars(b) for b in payload.blocks)
    if total_chars > _MAX_PAYLOAD_CHARS:
        errors.append(f"payload: total block text {total_chars} exceeds max {_MAX_PAYLOAD_CHARS}")

    return errors


def quarantine_payload(store: VectorStore, payload: IngestionPayload, errors: list[str]) -> str:
    key = str(uuid.uuid4())
    store.save_quarantine(
        key=key,
        system=payload.external_handle.system,
        native_id=payload.external_handle.native_id,
        raw_payload=payload.model_dump_json(),
        errors=json.dumps(errors),
    )
    return key


def _clause_key(value: str) -> str:
    """Comparison form of a clause: whitespace collapsed, case-folded, one trailing period removed."""
    key = " ".join(value.split()).casefold()
    return key[:-1] if key.endswith(".") else key


def resolve_refs(blocks: list[ContentBlock]) -> list[dict]:
    """Match every block's `refs` to blocks of the same document by clause.

    One row per reference and matching block: `resolved` (one block has the clause), `ambiguous` (several do: one row each)
    or `unresolved` (none: `target_ordinal` is None). Exact on the normalised clause, so "5.2" never matches "5.2.1".
    Blocks without a clause never match."""
    by_clause: dict[str, list[int]] = {}
    for ordinal, block in enumerate(blocks):
        if block.clause and block.clause.strip():
            by_clause.setdefault(_clause_key(block.clause), []).append(ordinal)
    rows: list[dict] = []
    for ordinal, block in enumerate(blocks):
        for seq, ref in enumerate(block.refs):
            targets = by_clause.get(_clause_key(ref.target_clause), [])
            status = "resolved" if len(targets) == 1 else "ambiguous" if targets else "unresolved"
            for target in targets or [None]:
                rows.append({"ordinal": ordinal, "seq": seq, "label": ref.label, "target_clause": ref.target_clause,
                             "status": status, "target_ordinal": target})
    return rows


def blocks_to_full_text(blocks: list[ContentBlock]) -> tuple[str, list[tuple[int, int]]]:
    parts: list[str] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    for block in blocks:
        parts.append(block.text)
        spans.append((pos, pos + len(block.text)))
        pos += len(block.text)
    return "".join(parts), spans


class _NoopAdapter:
    name = "noop"
    edge_types: frozenset[str] = frozenset()

    def structural_boundaries(self, text: str) -> list[tuple[int, int]]:
        return []

    def extract_references(self, text: str) -> list[tuple[str, str, str]]:
        return []

    def llm_boundary_prompt(self) -> Optional[str]:
        return None


class ContractBlockAdapter:
    """Wraps a base DomainAdapter so the segmenter's structural layer uses the
    contract's already-typed block boundaries directly instead of re-detecting
    structure via regex. Only the top-level call (whose `text` argument equals
    the entire `full_text`) returns the block spans; any recursive sub-call
    from the segmenter (operating on a single block's substring) returns no
    further structural boundaries, since a contract block is already the
    finest structural unit the client provides — the segmenter's
    semantic/size-fit layers take over from there."""

    name = "contract-block"

    def __init__(
        self,
        base_adapter: DomainAdapter,
        full_text: str,
        block_spans: list[tuple[int, int]],
    ) -> None:
        self._base = base_adapter
        self._full_text = full_text
        self._block_spans = block_spans
        self.edge_types = base_adapter.edge_types

    def structural_boundaries(self, text: str) -> list[tuple[int, int]]:
        if text == self._full_text:
            return self._block_spans
        return []

    def extract_references(self, text: str) -> list[tuple[str, str, str]]:
        return self._base.extract_references(text)

    def llm_boundary_prompt(self) -> Optional[str]:
        return self._base.llm_boundary_prompt()

    def is_document_local(self, target_name: str) -> bool:
        base_hook = getattr(self._base, "is_document_local", None)
        return bool(base_hook(target_name)) if base_hook is not None else False
