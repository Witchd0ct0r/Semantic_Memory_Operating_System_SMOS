from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from smos.ingest.contract import BlockRef, ContentBlock, ExternalHandle, IngestionPayload, resolve_refs, validate_payload
from smos.memory.vector_store import VectorStore
from smos.storage.migrations import STORE_MIGRATIONS, run_migrations
from smos.tools.ingest_tools import do_ingest_document_schema


def _block(text: str = "x\n", clause: str | None = None, refs: list[tuple[str, str]] | None = None) -> ContentBlock:
    return ContentBlock(block_type="paragraph", text=text, clause=clause,
                        refs=[BlockRef(label=label, target_clause=target) for label, target in (refs or [])])


def _payload(blocks: list[ContentBlock], native_id: str = "R1") -> IngestionPayload:
    return IngestionPayload(external_handle=ExternalHandle(system="s", native_id=native_id), blocks=blocks)


def test_payload_without_refs_is_unchanged() -> None:
    payload = _payload([ContentBlock(block_type="paragraph", text="Hello.\n")])
    assert validate_payload(payload) == [] and payload.blocks[0].refs == []


def test_blank_label_blank_clause_and_too_many_refs_are_rejected() -> None:
    errors = validate_payload(_payload([_block(refs=[(" ", "5.2")]), _block(refs=[("see 5.2", "  ")]),
                                        _block(refs=[("r", "1")] * 101)]))
    assert [e.split(":")[0] for e in errors] == ["blocks[0]", "blocks[1]", "blocks[2]"]
    assert all("refs" in e for e in errors)


def test_reference_text_counts_toward_the_payload_cap() -> None:
    big = [("l" * 60_000, "1")] * 100
    assert any(e.startswith("payload:") for e in validate_payload(_payload([_block(refs=big)])))


def test_resolve_refs_statuses_and_normalisation() -> None:
    blocks = [
        _block(clause="5.2."),                                                    # 0
        _block(clause="5.2.1"),                                                   # 1
        _block(clause="D.1"),                                                     # 2
        _block(clause="d.1"),                                                     # 3
        _block(clause=None, refs=[("Annex D.1", "D.1"), ("nothing", "9.9"), ("sub", "5.2.1"), ("ws", "  5.2  "),
                                  ("parent", "5.2")]),                            # 4
    ]
    rows = resolve_refs(blocks)
    by_seq: dict[int, list[dict]] = {}
    for row in rows:
        assert row["ordinal"] == 4
        by_seq.setdefault(row["seq"], []).append(row)
    assert [(r["status"], r["target_ordinal"]) for r in by_seq[0]] == [("ambiguous", 2), ("ambiguous", 3)]
    assert [(r["status"], r["target_ordinal"]) for r in by_seq[1]] == [("unresolved", None)]
    assert [(r["status"], r["target_ordinal"]) for r in by_seq[2]] == [("resolved", 1)]
    assert [(r["status"], r["target_ordinal"]) for r in by_seq[3]] == [("resolved", 0)]
    assert [(r["status"], r["target_ordinal"]) for r in by_seq[4]] == [("resolved", 0)]      # "5.2" is not "5.2.1"
    assert by_seq[0][0]["label"] == "Annex D.1" and by_seq[0][0]["target_clause"] == "D.1"


def test_blocks_without_a_clause_never_match() -> None:
    rows = resolve_refs([_block(clause=None), _block(refs=[("x", "None")])])
    assert [(r["status"], r["target_ordinal"]) for r in rows] == [("unresolved", None)]


def test_migration_7_creates_the_table() -> None:
    conn = sqlite3.connect(":memory:")
    run_migrations(conn, STORE_MIGRATIONS[:6])
    run_migrations(conn, STORE_MIGRATIONS)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(block_refs)")]
    assert cols == ["id", "doc_id", "ordinal", "seq", "label", "target_clause", "status", "target_ordinal"]
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] >= 7


@pytest.fixture
def store(tmp_path: Path) -> VectorStore:
    return VectorStore(persist_path=tmp_path / "data")


DOC = [
    ContentBlock(block_type="heading", text="5 Scope\n", heading_level=1, clause="5"),
    _block("The limits are in 5.2 and Annex D.\n", "5.1", [("5.2", "5.2"), ("Annex D", "D"), ("Table 9", "Table 9")]),
    _block("Limit text.\n", "5.2"),
    _block("Annex D first.\n", "D"),
    _block("Annex D again.\n", "d."),
]


def test_store_round_trip_and_replacement_on_reingest(store: VectorStore) -> None:
    doc_id = do_ingest_document_schema(_payload(DOC), store)["doc_id"]
    rows = store.get_block_refs(doc_id)
    assert [(r["ordinal"], r["seq"], r["status"], r["target_ordinal"]) for r in rows] == [
        (1, 0, "resolved", 2), (1, 1, "ambiguous", 3), (1, 1, "ambiguous", 4), (1, 2, "unresolved", None)]
    changed = [DOC[0], _block("The limits are in 5.2.\n", "5.1", [("5.2", "5.2")]), _block("Changed limit text here.\n", "5.2")]
    do_ingest_document_schema(_payload(changed), store)
    assert [(r["ordinal"], r["status"], r["target_ordinal"]) for r in store.get_block_refs(doc_id)] == [(1, "resolved", 2)]
    store.delete_blocks(doc_id)
    assert store.get_block_refs(doc_id) == []


def test_unchanged_text_resend_refreshes_the_references(store: VectorStore) -> None:
    first = do_ingest_document_schema(_payload(DOC), store)
    reference_free = [DOC[0], _block(DOC[1].text, "5.1"), *DOC[2:]]
    again = do_ingest_document_schema(_payload(reference_free), store)
    assert again["segments_kept"] is True and again["segment_ids"] == first["segment_ids"]
    assert store.get_block_refs(first["doc_id"]) == []


def _post(client, h) -> str:
    body = _payload(DOC).model_dump(mode="json")
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "success", r.text
    return r.json()["doc_id"]


def test_block_reads_return_refs_and_referenced_by(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    blocks = client.get(f"/api/v1/nodes/{doc_id}/blocks", params={"ordinals": "1,2,3,4"}, headers=h).json()["blocks"]
    refs = {r["label"]: r for r in blocks[0]["refs"]}
    assert refs["5.2"] == {"label": "5.2", "target_clause": "5.2", "status": "resolved", "targets": [2]}
    assert refs["Annex D"]["status"] == "ambiguous" and refs["Annex D"]["targets"] == [3, 4]
    assert refs["Table 9"]["status"] == "unresolved" and refs["Table 9"]["targets"] == []
    assert blocks[1]["referenced_by"] == [{"ordinal": 1, "label": "5.2"}] and blocks[1]["refs"] == []
    assert blocks[2]["referenced_by"] == [{"ordinal": 1, "label": "Annex D"}]
    assert blocks[3]["referenced_by"] == [{"ordinal": 1, "label": "Annex D"}]


def test_document_without_reference_rows_reads_empty_lists(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    app.state.store.save_block_refs(doc_id, [])                    # as for a document ingested before migration 7
    blocks = client.get(f"/api/v1/nodes/{doc_id}/blocks", params={"text": "false"}, headers=h).json()["blocks"]
    assert all(b["refs"] == [] and b["referenced_by"] == [] for b in blocks)
