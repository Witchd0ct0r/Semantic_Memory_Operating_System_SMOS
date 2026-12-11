from __future__ import annotations

NEW_KEYS = ("block_clause", "block_heading_path", "block_role", "block_quality", "block_derived")
FIGURE_TEXT = "Figure 3 Limit curve. Line chart of tumbling hysteresis, x cycles in thousands, y load in N.\n"
BLOCKS = [
    {"block_type": "heading", "text": "D.1 Limits\n", "heading_level": 2, "clause": "D.1", "heading_path": ["D", "D.1"]},
    {"block_type": "table", "text": "| Test | Limit |\n| A | 1 |\n", "clause": "Table 43", "role": "normative",
     "table": {"header_rows": 1, "rows": [["Test", "Limit"], ["A", "1"]]}},
    {"block_type": "equation", "text": "E = m c^2 relates the stored energy of the resting body.\n",
     "equation": {"format": "latex", "source": "E = m c^2"}},
    {"block_type": "figure", "text": FIGURE_TEXT, "clause": "Figure 3", "quality": ["ocr"],
     "figure": {"source_ref": {"location": "doc://norm", "page": 7}, "caption": "Figure 3 Limit curve",
                "description": "Line chart of tumbling hysteresis, x cycles in thousands, y load in N."}},
]


def _post(client, h, blocks=BLOCKS, native_id: str = "R1") -> dict:
    body = {"external_handle": {"system": "s", "native_id": native_id}, "blocks": blocks}
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _blocks(client, h, doc_id: str) -> tuple[str, list[dict]]:
    r = client.get(f"/api/v1/nodes/{doc_id}/text", params={"include": "blocks"}, headers=h)
    assert r.status_code == 200, r.text
    data = r.json()
    return data["text"], data["blocks"]


def test_post_rich_document_and_read_blocks(api) -> None:
    client, h, _app = api
    result = _post(client, h)
    assert result["status"] == "success", result
    text, blocks = _blocks(client, h, result["doc_id"])
    assert "".join(text[b["char_start"]:b["char_end"]] for b in blocks) == text
    assert [b["block_type"] for b in blocks] == ["heading", "table", "equation", "figure"]
    assert blocks[0]["clause"] == "D.1" and blocks[0]["heading_path"] == ["D", "D.1"]
    assert blocks[1]["role"] == "normative" and blocks[1]["details"]["rows"][1] == ["A", "1"]
    assert blocks[2]["details"] == {"format": "latex", "source": "E = m c^2"}
    figure = blocks[3]
    assert figure["derived"] is True and figure["quality"] == ["ocr"]
    assert figure["details"]["source_ref"]["location"] == "doc://norm" and figure["details"]["source_ref"]["page"] == 7


def test_hit_carries_scalar_rich_fields_but_not_details(api) -> None:
    client, h, _app = api
    _post(client, h)
    r = client.post("/api/v1/query", json={"query": "tumbling hysteresis load cycles", "k": 3}, headers=h)
    assert r.status_code == 200, r.text
    meta = next(x["metadata"] for x in r.json()["results"] if x["metadata"].get("block_type") == "figure")
    assert meta["block_clause"] == "Figure 3" and meta["block_derived"] is True and meta["block_quality"] == ["ocr"]
    assert all(key in meta for key in NEW_KEYS)
    assert "details" not in meta and "block_details" not in meta


def test_invalid_rich_payload_is_quarantined_over_http(api) -> None:
    client, h, _app = api
    ragged = [{"block_type": "table", "text": "| a | b |\n| c |\n", "table": {"rows": [["a", "b"], ["c"]]}}]
    result = _post(client, h, blocks=ragged, native_id="BAD")
    assert result["status"] == "quarantined"
    assert any(e.startswith("blocks[0]:") for e in result["errors"])


def test_pre_rich_document_gives_null_keys(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)["doc_id"]
    store = app.state.store
    with store._lock:
        store._db.execute("UPDATE document_blocks SET clause = NULL, heading_path = NULL, role = NULL, "
                          "quality = NULL, derived = NULL, details = NULL WHERE doc_id = ?", (doc_id,))
        store._db.commit()
    _text, blocks = _blocks(client, h, doc_id)
    for b in blocks:
        assert all(b[k] is None for k in ("clause", "heading_path", "role", "quality", "derived", "details"))
    r = client.post("/api/v1/query", json={"query": "tumbling hysteresis load cycles", "k": 3}, headers=h)
    meta = next(x["metadata"] for x in r.json()["results"] if x["metadata"].get("block_type") == "figure")
    assert all(meta[key] is None for key in NEW_KEYS)
