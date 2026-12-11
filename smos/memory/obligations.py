"""List the sentences of a document that state an obligation ("shall", "must", "muss", ...), with where they sit.

Computed from the stored blocks when asked, so a change to the phrase list applies at once and nothing needs re-ingesting.
Blocks that are headings, equations or `derived` (parser-written) are skipped."""
from __future__ import annotations

import re
from typing import Optional

from smos.ingest.segmenter import _split_sentences
from smos.memory.block_reader import read_blocks
from smos.memory.vector_store import VectorStore

_PHRASES = (
    "shall", "must", "is to be", "are to be", "has to", "have to",
    "muss", "müssen", "soll", "sollen", "darf nicht", "dürfen nicht", "ist zu", "sind zu",
)
# whole words, longest alternative first ("sollen" before "soll"), case-insensitive
_PATTERN = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(p) for p in sorted(_PHRASES, key=len, reverse=True)) + r")(?!\w)",
    re.IGNORECASE,
)
_SKIPPED_TYPES = frozenset({"heading", "equation"})


def find_obligations(
    store: VectorStore,
    doc_id: str,
    roles: Optional[list[str]] = None,
    ordinals: Optional[list[int]] = None,
    limit: int = 500,
    offset: int = 0,
) -> Optional[dict]:
    """None when `doc_id` is not a document node. Otherwise every obligation sentence in block order, `limit` of them from
    `offset`. `char_start` / `char_end` are offsets inside the block text, so `block_text[char_start:char_end] == sentence`.
    `roles` keeps only blocks whose role is one of them (a block with no role is then excluded)."""
    read = read_blocks(store, doc_id, ordinals, with_text=True)
    if read is None:
        return None
    wanted_roles = set(roles or [])
    found: list[dict] = []
    for block in read["blocks"]:
        if block["block_type"] in _SKIPPED_TYPES or block.get("derived"):
            continue
        if wanted_roles and block.get("role") not in wanted_roles:
            continue
        text = block["text"]
        for span_start, span_end in _split_sentences(text):
            raw = text[span_start:span_end]
            start = span_start + (len(raw) - len(raw.lstrip()))
            end = span_end - (len(raw) - len(raw.rstrip()))
            match = _PATTERN.search(text, start, end)
            if match is None:
                continue
            found.append({
                "ordinal": block["ordinal"],
                "clause": block.get("clause"),
                "heading_path": block.get("heading_path"),
                "role": block.get("role"),
                "block_type": block["block_type"],
                "sentence": text[start:end],
                "modal": match.group(0).lower(),
                "char_start": start,
                "char_end": end,
            })
    return {
        "doc_id": doc_id,
        "document_hash": read["document_hash"],
        "complete": read["complete"],
        "total": len(found),
        "obligations": found[offset:offset + limit],
    }
