from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from smos.ingest.contract import (
    ContentBlock,
    EquationDetail,
    ExternalHandle,
    FigureDetail,
    IngestionPayload,
    SourceRef,
    TableDetail,
    derive_doc_id,
)
from smos.memory.vector_store import VectorStore
from smos.storage.migrations import STORE_MIGRATIONS, run_migrations
from smos.tools.ingest_tools import do_ingest_document_schema

NEW_COLUMNS = ["clause", "heading_path", "role", "quality", "derived", "details"]
FIGURE_TEXT = "Bild 3 Grenzkurve. Liniendiagramm, x Zeit in h, y Last in N, Grenzwert ≤ 5 N.\n"


@pytest.fixture
def store(tmp_path: Path) -> VectorStore:
    return VectorStore(persist_path=tmp_path / "data")


def _blocks(clause: str = "D.1", role: str | None = "normative") -> list[ContentBlock]:
    return [
        ContentBlock(block_type="heading", text="D.1 Limits\n", heading_level=2, clause=clause,
                     heading_path=["D", "D.1"]),
        ContentBlock(block_type="table", text="| Test | Limit |\n| A | 1 |\n", clause="Table 43", role=role,
                     table=TableDetail(header_rows=1, rows=[["Test", "Limit"], ["A", "1"]]),
                     quality=["table_flattened"]),
        ContentBlock(block_type="equation", text="α ≤ β · γ\n",
                     equation=EquationDetail(format="latex", source="α ≤ β · γ")),
        ContentBlock(block_type="figure", text=FIGURE_TEXT,
                     figure=FigureDetail(source_ref=SourceRef(location="doc://norm", page=7, region=[1, 2, 3, 4]),
                                         caption="Bild 3 Grenzkurve",
                                         description="Liniendiagramm, x Zeit in h, y Last in N, Grenzwert ≤ 5 N.")),
    ]


def _payload(blocks: list[ContentBlock], native_id: str = "R1") -> IngestionPayload:
    return IngestionPayload(external_handle=ExternalHandle(system="s", native_id=native_id), blocks=blocks)


def test_migration_6_adds_columns() -> None:
    conn = sqlite3.connect(":memory:")
    run_migrations(conn, STORE_MIGRATIONS[:5])
    conn.execute("INSERT INTO document_blocks VALUES ('d', 0, 0, 5, 'paragraph')")
    run_migrations(conn, STORE_MIGRATIONS)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(document_blocks)")]
    assert cols == ["doc_id", "ordinal", "char_start", "char_end", "block_type", *NEW_COLUMNS]
    row = conn.execute("SELECT doc_id, char_end, block_type, clause, details FROM document_blocks").fetchone()
    assert row == ("d", 5, "paragraph", None, None)
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] >= 6


def test_rich_fields_round_trip(store: VectorStore) -> None:
    blocks = _blocks()
    doc_id = do_ingest_document_schema(_payload(blocks), store)["doc_id"]
    stored = store.get_blocks(doc_id)
    assert [b["block_type"] for b in stored] == ["heading", "table", "equation", "figure"]
    assert (stored[0]["clause"], stored[0]["heading_path"]) == ("D.1", ["D", "D.1"])
    assert (stored[1]["clause"], stored[1]["role"], stored[1]["quality"]) == ("Table 43", "normative", ["table_flattened"])
    assert stored[1]["details"] == blocks[1].table.model_dump(mode="json")
    assert stored[2]["details"] == blocks[2].equation.model_dump(mode="json")
    assert stored[2]["details"]["source"] == "α ≤ β · γ"
    assert stored[3]["details"] == blocks[3].figure.model_dump(mode="json")
    assert [b["derived"] for b in stored] == [False, False, False, True]
    assert stored[0]["details"] is None and stored[0]["role"] is None and stored[0]["quality"] == []


def test_block_containing_has_scalars_but_no_details(store: VectorStore) -> None:
    doc_id = do_ingest_document_schema(_payload(_blocks()), store)["doc_id"]
    figure = store.get_blocks(doc_id)[3]
    found = store.block_containing(doc_id, figure["char_start"])
    assert found["ordinal"] == 3 and found["derived"] is True and found["clause"] is None
    assert "details" not in found


def test_resend_unchanged_text_refreshes_details(store: VectorStore) -> None:
    do_ingest_document_schema(_payload(_blocks(role=None)), store)
    result = do_ingest_document_schema(_payload(_blocks(clause="D.2", role="note")), store)
    assert result["segments_kept"] is True
    stored = store.get_blocks(result["doc_id"])
    assert stored[0]["clause"] == "D.2" and stored[1]["role"] == "note"


def test_reingest_changed_text_replaces_details(store: VectorStore) -> None:
    do_ingest_document_schema(_payload(_blocks()), store)
    result = do_ingest_document_schema(_payload([ContentBlock(block_type="paragraph", text="Plain new text.\n")]), store)
    stored = store.get_blocks(result["doc_id"])
    assert len(stored) == 1 and stored[0]["clause"] is None and stored[0]["details"] is None


def test_old_row_reads_as_null(store: VectorStore) -> None:
    doc_id = derive_doc_id("s", "OLD")
    with store._lock:
        store._db.execute(
            "INSERT INTO document_blocks (doc_id, ordinal, char_start, char_end, block_type) VALUES (?,?,?,?,?)",
            (doc_id, 0, 0, 4, "paragraph"),
        )
        store._db.commit()
    full, light = store.get_blocks(doc_id)[0], store.block_containing(doc_id, 1)
    assert set(NEW_COLUMNS) <= set(full) and set(NEW_COLUMNS) - {"details"} <= set(light)
    for found in (full, light):
        assert all(found[k] is None for k in NEW_COLUMNS if k in found)
