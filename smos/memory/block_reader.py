"""Read a document's parser blocks with their exact text.

The text is rebuilt from the document's segments (`reconstruct`) and sliced by the stored block offsets, so what is returned is
the text that was ingested, character for character. `GET /nodes/{id}/blocks`, `block_text` on hits and `POST /verify` all read
through here."""
from __future__ import annotations

from typing import Optional

from smos.memory.exact_retrieval import reconstruct
from smos.memory.vector_store import VectorStore


def read_blocks(
    store: VectorStore,
    doc_id: str,
    ordinals: Optional[list[int]] = None,
    with_text: bool = True,
) -> Optional[dict]:
    """The blocks of one document. `ordinals=None` selects every block. Returns None when `doc_id` is not a document node.

    `missing` lists requested ordinals that are not stored (a document ingested before blocks were stored has none).
    `block_count` is how many blocks the document has stored (0 for one ingested before blocks were stored).
    `complete` is False while the document's segments do not tile its text; slices are not trustworthy then."""
    node = store.graph.get_node(doc_id)
    if node is None or node["type"] != "document":
        return None
    document = reconstruct(store, doc_id)
    stored = {b["ordinal"]: b for b in store.get_blocks(doc_id)}
    if ordinals is None:
        wanted, missing = sorted(stored), []
    else:
        asked = list(dict.fromkeys(ordinals))
        wanted = sorted(o for o in asked if o in stored)
        missing = [o for o in asked if o not in stored]
    text = document["text"]
    refs_by_source: dict[int, dict[int, dict]] = {}
    referenced_by: dict[int, list[dict]] = {}
    for row in store.get_block_refs(doc_id):
        ref = refs_by_source.setdefault(row["ordinal"], {}).setdefault(row["seq"], {
            "label": row["label"], "target_clause": row["target_clause"], "status": row["status"], "targets": []})
        if row["target_ordinal"] is not None:
            ref["targets"].append(row["target_ordinal"])
            referenced_by.setdefault(row["target_ordinal"], []).append({"ordinal": row["ordinal"], "label": row["label"]})
    blocks = []
    for ordinal in wanted:
        block = dict(stored[ordinal])
        block["length"] = block["char_end"] - block["char_start"]
        if with_text:
            block["text"] = text[block["char_start"]:block["char_end"]]
        block["refs"] = [refs_by_source.get(ordinal, {})[seq] for seq in sorted(refs_by_source.get(ordinal, {}))]
        block["referenced_by"] = referenced_by.get(ordinal, [])
        blocks.append(block)
    return {
        "doc_id": doc_id,
        "document_hash": document.get("document_hash"),
        "char_length": document.get("char_length"),
        "complete": document["complete"],
        "blocks": blocks,
        "missing": missing,
        "block_count": len(stored),
    }
