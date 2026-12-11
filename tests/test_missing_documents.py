from __future__ import annotations

import pytest

from smos.admin import tokens
from smos.ingest.adapters.registry import register_adapter, reset_registry
from smos.ingest.adapters.requirements import RequirementsAdapter


@pytest.fixture(autouse=True)
def _cites_is_a_registered_edge_type():
    """`cites` comes from the requirements adapter; other tests reset the registry, so register it here."""
    reset_registry()
    register_adapter(RequirementsAdapter())
    yield
    reset_registry()


def _doc(client, h, native_id: str, tags: list[str], links: list[dict] | None = None, system: str = "norms") -> str:
    body = {"external_handle": {"system": system, "native_id": native_id}, "domain_tags": tags, "doc_name": f"Name of {native_id}",
            "blocks": [{"block_type": "paragraph", "text": f"Text of document {native_id} for the missing document report.\n"}],
            "source_links": links or []}
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "success", r.text
    return r.json()["doc_id"]


def _missing(client, h, **params) -> dict:
    r = client.get("/api/v1/missing-documents", params=params, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _setup(client, h) -> tuple[str, str]:
    a = _doc(client, h, "A", ["norm:A"], [{"target_native_id": "X", "edge_type": "cites", "metadata": {"clause": "4.2"}},
                                          {"target_native_id": "Y", "edge_type": "cites"}])
    b = _doc(client, h, "B", ["norm:B"], [{"target_native_id": "X", "edge_type": "cites"}])
    return a, b


def test_lists_cited_but_never_ingested_documents_with_who_cites_them(api) -> None:
    client, h, _app = api
    a, b = _setup(client, h)
    data = _missing(client, h)
    assert data["total"] == 2
    first, second = data["documents"]
    assert first["external_handle"] == {"system": "norms", "native_id": "X"} and first["cite_count"] == 2
    assert second["external_handle"]["native_id"] == "Y" and second["cite_count"] == 1
    by_doc = {c["doc_id"]: c for c in first["cited_by"]}
    assert set(by_doc) == {a, b}
    assert by_doc[a] == {"doc_id": a, "doc_name": "Name of A", "edge_type": "cites", "clause": "4.2"}
    assert by_doc[b]["clause"] is None and first["name"]


def test_tag_filter_scopes_the_citing_documents(api) -> None:
    client, h, _app = api
    _setup(client, h)
    only_a = _missing(client, h, tag="norm:A")
    assert [(d["external_handle"]["native_id"], d["cite_count"]) for d in only_a["documents"]] == [("X", 1), ("Y", 1)]
    only_b = _missing(client, h, tag="norm:B")
    assert [(d["external_handle"]["native_id"], d["cite_count"]) for d in only_b["documents"]] == [("X", 1)]
    assert only_b["total"] == 1
    assert _missing(client, h, tag="norm:Z")["documents"] == []


def test_edge_type_filter(api) -> None:
    client, h, _app = api
    _setup(client, h)
    assert _missing(client, h, edge_type="references")["documents"] == []
    assert _missing(client, h, edge_type="cites")["total"] == 2


def test_a_document_ingested_later_is_no_longer_missing(api) -> None:
    client, h, _app = api
    _setup(client, h)
    _doc(client, h, "X", ["norm:X"])
    data = _missing(client, h)
    assert [d["external_handle"]["native_id"] for d in data["documents"]] == ["Y"]


def test_placeholder_without_citation_and_other_system_are_handled(api) -> None:
    client, h, app = api
    _setup(client, h)
    app.state.store.graph.add_node("orphan-placeholder", "document", "orphan",
                                   metadata={"placeholder": True, "system": "norms", "native_id": "ORPHAN"})
    _doc(client, h, "C", ["norm:C"], [{"target_native_id": "X", "edge_type": "cites", "metadata": {"target_system": "other"}}])
    data = _missing(client, h)
    ids = [(d["external_handle"]["system"], d["external_handle"]["native_id"]) for d in data["documents"]]
    assert ("norms", "ORPHAN") not in ids
    assert ("other", "X") in ids and ("norms", "X") in ids


def test_paging_keeps_a_stable_total(api) -> None:
    client, h, _app = api
    _setup(client, h)
    page1 = _missing(client, h, limit=1, offset=0)
    page2 = _missing(client, h, limit=1, offset=1)
    assert page1["total"] == page2["total"] == 2
    assert page1["documents"][0]["external_handle"]["native_id"] == "X"
    assert page2["documents"][0]["external_handle"]["native_id"] == "Y"
    assert client.get("/api/v1/missing-documents", params={"limit": 0}, headers=h).status_code == 422


def test_read_only_token_and_no_token(api) -> None:
    client, h, app = api
    _setup(client, h)
    _id, read_only = tokens.create_token(app.state.admin_db, "ro", scope="read")
    ok = client.get("/api/v1/missing-documents", headers={"Authorization": f"Bearer {read_only}"})
    assert ok.status_code == 200 and ok.json()["total"] == 2
    assert client.get("/api/v1/missing-documents").status_code == 401
