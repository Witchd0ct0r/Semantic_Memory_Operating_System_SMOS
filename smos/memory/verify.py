"""Check quotes against the exact text of the blocks they cite.

A quote is `exact` when it occurs character for character in the block. If only whitespace differs (line breaks, doubled or
non-breaking spaces) it is `whitespace_normalized`, and says so. Nothing else is normalised: no Unicode compatibility folding,
because that would turn a garbled glyph into the letter it resembles and pass a quote that is not in the source."""
from __future__ import annotations

import re
from typing import Optional

from smos.memory.block_reader import read_blocks
from smos.memory.vector_store import VectorStore

_WHITESPACE_RUN = re.compile(r"\s+")


def _collapse(text: str) -> tuple[str, list[int]]:
    """Whitespace runs become one space. Returns the collapsed text and, per collapsed character, its index in `text`."""
    chars: list[str] = []
    origin: list[int] = []
    last = 0
    for match in _WHITESPACE_RUN.finditer(text):
        chars.append(text[last:match.start()])
        origin.extend(range(last, match.start()))
        chars.append(" ")
        origin.append(match.start())
        last = match.end()
    chars.append(text[last:])
    origin.extend(range(last, len(text)))
    return "".join(chars), origin


def match_quote(block_text: str, quote: str) -> Optional[tuple[str, int, int]]:
    """(status, char_start, char_end) of the first occurrence, offsets into `block_text`; None when absent."""
    index = block_text.find(quote)
    if index >= 0:
        return "exact", index, index + len(quote)
    wanted = _WHITESPACE_RUN.sub(" ", quote).strip()
    if not wanted:
        return None
    collapsed, origin = _collapse(block_text)
    index = collapsed.find(wanted)
    if index < 0:
        return None
    return "whitespace_normalized", origin[index], origin[index + len(wanted) - 1] + 1


def verify_quotes(store: VectorStore, checks: list[dict]) -> list[dict]:
    """One result per check, in input order. Each check is {doc_id, ordinal, quote}."""
    wanted: dict[str, set[int]] = {}
    for check in checks:
        wanted.setdefault(check["doc_id"], set()).add(check["ordinal"])
    reads = {doc_id: read_blocks(store, doc_id, sorted(ordinals), with_text=True) for doc_id, ordinals in wanted.items()}

    results = []
    for check in checks:
        read = reads[check["doc_id"]]
        result: dict = {"doc_id": check["doc_id"], "ordinal": check["ordinal"],
                        "document_hash": read["document_hash"] if read else None}
        if read is None:
            result.update(status="unknown_block", reason="unknown document")
        elif not read["complete"]:
            result.update(status="unknown_block", reason="incomplete document")
        elif read["block_count"] == 0:
            result.update(status="unknown_block", reason="no stored blocks")
        else:
            block = next((b for b in read["blocks"] if b["ordinal"] == check["ordinal"]), None)
            if block is None:
                result.update(status="unknown_block", reason="unknown ordinal")
            elif block["derived"]:
                result["status"] = "derived"
            else:
                found = match_quote(block["text"], check["quote"])
                if found is None:
                    result["status"] = "not_found"
                else:
                    result.update(status=found[0], char_start=found[1], char_end=found[2])
        results.append(result)
    return results
