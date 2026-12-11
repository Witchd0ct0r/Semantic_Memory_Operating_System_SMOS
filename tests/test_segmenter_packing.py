from __future__ import annotations

from pathlib import Path

import pytest

from smos.ingest.contract import ContentBlock, ExternalHandle, IngestionPayload
from smos.ingest.segmenter import (
    _MAX_SEGMENT_CHARS,
    _PACK_TARGET_CHARS,
    _build_span_tree,
    _fixed_size_split,
    _flatten_leaves,
    _pack_spans,
)
from smos.memory.vector_store import VectorStore
from smos.tools.ingest_tools import do_ingest_document_schema


class _NoStructureAdapter:
    name = "no-structure"
    edge_types: frozenset[str] = frozenset()

    def structural_boundaries(self, text: str) -> list[tuple[int, int]]:
        return []

    def extract_references(self, text: str) -> list[tuple[str, str, str]]:
        return []

    def llm_boundary_prompt(self):
        return None


COHERENT = " ".join(
    f"Sentence {i} states that the brake caliper bolt torque shall be checked on rig number {i} before use."
    for i in range(40)
)


def _tiles(text: str, spans: list[tuple[int, int]]) -> bool:
    return (spans[0][0] == 0 and spans[-1][1] == len(text)
            and all(a[1] == b[0] for a, b in zip(spans, spans[1:]))
            and "".join(text[s:e] for s, e in spans) == text)


def test_coherent_text_is_cut_only_at_sentence_ends() -> None:
    spans = _pack_spans(COHERENT)
    assert len(spans) > 1 and _tiles(COHERENT, spans)
    assert all(e - s <= _PACK_TARGET_CHARS for s, e in spans)
    assert all(COHERENT[s:e].rstrip().endswith(".") for s, e in spans)
    assert all(COHERENT[s].isupper() for s, _ in spans)


def test_packing_fills_up_to_the_limit() -> None:
    first = _pack_spans(COHERENT)[0]
    assert 600 < first[1] - first[0] <= _PACK_TARGET_CHARS == 700


def test_oversized_sentence_is_cut_on_line_breaks() -> None:
    text = "".join(f"row {i} | alpha | beta\n" for i in range(60))
    assert len(text) > _MAX_SEGMENT_CHARS
    spans = _pack_spans(text)
    assert len(spans) > 1 and _tiles(text, spans)
    assert all(text[s:e].endswith("\n") and e - s <= _PACK_TARGET_CHARS for s, e in spans)


def test_oversized_line_falls_back_to_fixed_windows() -> None:
    text = "x" * 2000
    assert _pack_spans(text) == _fixed_size_split(text)


def test_only_the_oversized_sentence_is_windowed() -> None:
    text = "Short one. " + ("y" * 1000) + ". Short two."
    spans = _pack_spans(text)
    assert _tiles(text, spans)
    assert text[spans[0][0]:spans[0][1]].startswith("Short one. ")
    assert text[spans[-1][0]:spans[-1][1]].endswith("Short two.")
    assert all(e - s <= _PACK_TARGET_CHARS for s, e in spans)


def test_tiling_with_unicode_leading_and_trailing_whitespace() -> None:
    text = "  " + "Die Last darf α ≤ 5 N nicht überschreiten, d. h. höchstens fünf Newton. " * 30 + "Ende"
    spans = _pack_spans(text)
    assert _tiles(text, spans) and all(e - s <= _PACK_TARGET_CHARS for s, e in spans)


def test_short_and_empty_text() -> None:
    assert _pack_spans("A short paragraph.") == [(0, 18)]
    assert _pack_spans("") == [(0, 0)]


def test_tree_cuts_a_coherent_block_at_sentence_ends() -> None:
    root = _build_span_tree(COHERENT, 0, len(COHERENT), _NoStructureAdapter())
    leaves = _flatten_leaves(root)
    assert len(leaves) > 1 and all(l.end - l.start <= _MAX_SEGMENT_CHARS for l in leaves)
    assert all(COHERENT[l.start:l.end].rstrip().endswith(".") for l in leaves)


def test_stored_segments_are_whole_sentences(tmp_path: Path) -> None:
    store = VectorStore(persist_path=tmp_path / "data")
    payload = IngestionPayload(external_handle=ExternalHandle(system="s", native_id="P1"),
                               blocks=[ContentBlock(block_type="paragraph", text=COHERENT + "\n")])
    doc_id = do_ingest_document_schema(payload, store)["doc_id"]
    ids = store.get_segment_ids_by_doc(doc_id)
    records = sorted(store.get_many(ids).values(), key=lambda r: r["metadata"]["ordinal"])
    assert len(records) > 1
    assert all(r["content"].rstrip().endswith(".") and r["content"][0].isupper() for r in records)
    assert "".join(r["content"] for r in records) == COHERENT + "\n"
