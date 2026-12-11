from __future__ import annotations

from pathlib import Path

import pytest

from smos.ingest.contract import ContentBlock, ExternalHandle, IngestionPayload
from smos.memory.vector_store import VectorStore
from smos.tools.ingest_tools import do_ingest_document_schema

TEXT = ["1 Scope\nThis standard applies to widgets used in vehicles of all kinds.\n",
        "2 Limits\nThe maximum permitted deflection shall not exceed two millimetres.\n"]


@pytest.fixture
def store(tmp_path: Path) -> VectorStore:
    return VectorStore(persist_path=tmp_path / "data")


def _payload() -> IngestionPayload:
    return IngestionPayload(
        external_handle=ExternalHandle(system="s", native_id="D1"),
        blocks=[ContentBlock(block_type="paragraph", text=t) for t in TEXT], domain_tags=["norm:A"],
    )


def test_force_rebuilds_an_unchanged_document(store: VectorStore) -> None:
    first = do_ingest_document_schema(_payload(), store)
    forced = do_ingest_document_schema(_payload(), store, force=True)
    assert forced["status"] == "success" and forced["segments_kept"] is False
    assert set(forced["segment_ids"]).isdisjoint(first["segment_ids"])
    ids = store.get_segment_ids_by_doc(forced["doc_id"])
    assert len(ids) == len(set(ids)) == forced["segment_count"] and set(ids) == set(forced["segment_ids"])


def test_without_force_the_fast_path_keeps_ids(store: VectorStore) -> None:
    first = do_ingest_document_schema(_payload(), store)
    again = do_ingest_document_schema(_payload(), store)
    assert again["segments_kept"] is True and again["segment_ids"] == first["segment_ids"]


def test_force_over_http(api) -> None:
    client, h, _app = api
    body = {"external_handle": {"system": "s", "native_id": "D1"},
            "blocks": [{"block_type": "paragraph", "text": t} for t in TEXT]}
    first = client.post("/api/v1/documents", json=body, headers=h).json()
    plain = client.post("/api/v1/documents", json=body, headers=h).json()
    forced = client.post("/api/v1/documents", params={"force": "true"}, json=body, headers=h).json()
    assert plain["segments_kept"] is True and forced["segments_kept"] is False
    assert set(forced["segment_ids"]).isdisjoint(first["segment_ids"])
