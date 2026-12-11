from __future__ import annotations

from smos.memory.block_reader import read_blocks

BLOCKS = [
    {"block_type": "heading", "text": "D.1 Grenzwerte\n", "heading_level": 2, "clause": "D.1", "heading_path": ["D", "D.1"]},
    {"block_type": "paragraph", "text": "Die Last darf 5 N nicht überschreiten, d. h. α ≤ 5 N.\n", "role": "normative"},
    {"block_type": "table", "text": "| Test | Limit |\n| A | 1 |\n", "clause": "Table 43",
     "table": {"header_rows": 1, "rows": [["Test", "Limit"], ["A", "1"]]}},
    {"block_type": "figure", "text": "Figure 3 Limit curve. Line chart of load over time in hours.\n", "clause": "Figure 3",
     "figure": {"source_ref": {"location": "doc://norm", "page": 4}, "caption": "Figure 3 Limit curve",
                "description": "Line chart of load over time in hours."}},
]


def _post(client, h) -> str:
    body = {"external_handle": {"system": "s", "native_id": "B1"}, "blocks": BLOCKS}
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "success", r.text
    return r.json()["doc_id"]


def test_read_selected_blocks_with_exact_text(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    result = read_blocks(app.state.store, doc_id, [1, 3])
    assert [b["ordinal"] for b in result["blocks"]] == [1, 3] and result["missing"] == []
    assert result["blocks"][0]["text"] == BLOCKS[1]["text"] and result["blocks"][0]["role"] == "normative"
    assert result["blocks"][1]["text"] == BLOCKS[3]["text"] and result["blocks"][1]["derived"] is True
    assert result["blocks"][1]["details"]["source_ref"]["page"] == 4
    assert result["complete"] is True and result["document_hash"] and result["char_length"] == sum(len(b["text"]) for b in BLOCKS)


def test_listing_without_text_is_a_table_of_contents(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    result = read_blocks(app.state.store, doc_id, None, with_text=False)
    assert [b["ordinal"] for b in result["blocks"]] == [0, 1, 2, 3]
    assert all("text" not in b and b["length"] == b["char_end"] - b["char_start"] for b in result["blocks"])
    assert [b["clause"] for b in result["blocks"]] == ["D.1", None, "Table 43", "Figure 3"]


def test_unknown_ordinal_is_reported_missing_and_unknown_doc_is_none(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    assert read_blocks(app.state.store, doc_id, [1, 9])["missing"] == [9]
    assert read_blocks(app.state.store, "nope") is None


def test_document_without_stored_blocks_returns_empty_list(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    app.state.store.delete_blocks(doc_id)
    result = read_blocks(app.state.store, doc_id, [0, 1])
    assert result["blocks"] == [] and result["missing"] == [0, 1]


def test_route_ordinals_around_and_toc(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    base = f"/api/v1/nodes/{doc_id}/blocks"
    by_ordinals = client.get(base, params={"ordinals": "1,3"}, headers=h)
    assert by_ordinals.status_code == 200
    data = by_ordinals.json()
    assert [b["ordinal"] for b in data["blocks"]] == [1, 3] and data["blocks"][0]["text"] == BLOCKS[1]["text"]
    docs = client.get("/api/v1/documents", headers=h).json()["documents"]
    assert data["document_hash"] == next(d["document_hash"] for d in docs if d["id"] == doc_id)
    around = client.get(base, params={"around": 2, "radius": 1}, headers=h).json()
    assert [b["ordinal"] for b in around["blocks"]] == [1, 2, 3]
    default_radius = client.get(base, params={"around": 0}, headers=h).json()
    assert [b["ordinal"] for b in default_radius["blocks"]] == [0, 1]
    toc = client.get(base, params={"text": "false"}, headers=h).json()
    assert [b["ordinal"] for b in toc["blocks"]] == [0, 1, 2, 3] and all("text" not in b for b in toc["blocks"])


def test_route_rejects_bad_requests(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    base = f"/api/v1/nodes/{doc_id}/blocks"
    assert client.get(base, headers=h).status_code == 400                                          # text without a selector
    assert client.get(base, params={"ordinals": "1", "around": 1}, headers=h).status_code == 400
    assert client.get(base, params={"ordinals": "a,b"}, headers=h).status_code == 400
    assert client.get(base, params={"ordinals": ",".join(str(i) for i in range(201))}, headers=h).status_code == 400
    assert client.get(base, params={"around": 1, "radius": 11}, headers=h).status_code == 400
    assert client.get("/api/v1/nodes/nope/blocks", params={"ordinals": "0"}, headers=h).status_code == 404
    assert client.get(base, params={"ordinals": "0"}).status_code == 401
