from __future__ import annotations

QUERY = "brake caliper bolt torque calibration fixture"


def _doc(client, h, name: str, summary: str | None = None) -> str:
    sentence = f"The {name} fixture clamps the brake caliper bolt during torque calibration of the test rig. "
    body = {"external_handle": {"system": "s", "native_id": name},
            "blocks": [{"block_type": "paragraph", "text": sentence * 25 + "\n"}]}
    if summary:
        body["summary"] = summary
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "success", r.text
    return r.json()["doc_id"]


def _four_docs(client, h, summary: str | None = None) -> list[str]:
    return [_doc(client, h, n, summary) for n in ("alpha", "beta", "gamma", "delta")]


def _query(client, h, **extra) -> dict:
    r = client.post("/api/v1/query", json={"query": QUERY, "k": extra.pop("k", 8), **extra}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _pairs(result: dict) -> list[tuple]:
    return [(x["metadata"]["doc_id"], x["metadata"]["block_ordinal"]) for x in result["results"]]


def test_without_dedupe_one_block_fills_several_slots(api) -> None:
    client, h, _app = api
    _four_docs(client, h)
    pairs = _pairs(_query(client, h, k=8))
    assert len(pairs) == 8 and len(set(pairs)) < len(pairs)


def test_dedupe_blocks_returns_one_hit_per_block(api) -> None:
    client, h, _app = api
    _four_docs(client, h)
    result = _query(client, h, k=4, dedupe_blocks=True)
    pairs = _pairs(result)
    assert len(pairs) == 4 and len(set(pairs)) == 4


def test_dedupe_pages_do_not_repeat_a_block(api) -> None:
    client, h, _app = api
    _four_docs(client, h)
    first = _pairs(_query(client, h, k=2, offset=0, dedupe_blocks=True))
    second = _pairs(_query(client, h, k=2, offset=2, dedupe_blocks=True))
    assert len(first) == 2 and len(second) == 2 and set(first).isdisjoint(second)


def test_segments_only_drops_plain_notes_and_keeps_total(api) -> None:
    client, h, _app = api
    _four_docs(client, h)
    note = client.post("/api/v1/memories", json={"type": "doc", "content": "Plain note: " + QUERY}, headers=h).json()["id"]
    default = _query(client, h, k=20)
    only = _query(client, h, k=20, segments_only=True)
    assert note in [x["id"] for x in default["results"]]
    assert note not in [x["id"] for x in only["results"]]
    assert all(x["metadata"].get("doc_id") for x in only["results"])
    assert only["total"] == default["total"]


def test_compact_drops_repeated_summaries_and_bookkeeping(api) -> None:
    client, h, _app = api
    _four_docs(client, h, summary="Summary of a fixture document.")
    plain = _query(client, h, k=3)["results"][0]
    compact = _query(client, h, k=3, compact=True)["results"][0]
    assert plain["document_summary"] and "tier" in plain["metadata"] and "timestamp" in plain["metadata"]
    for key in ("document_summary", "document_summary_source", "section_summary", "section_summary_source", "summary_source"):
        assert compact[key] is None
    for key in ("tier", "timestamp", "source_ids"):
        assert key not in compact["metadata"]
    for key in ("rank", "score", "content", "id"):
        assert compact[key] is not None
    assert compact["metadata"]["block_ordinal"] is not None and compact["metadata"]["doc_id"]


def test_block_text_is_the_exact_block(api) -> None:
    client, h, _app = api
    _four_docs(client, h)
    note = client.post("/api/v1/memories", json={"type": "doc", "content": "Plain note: " + QUERY}, headers=h).json()["id"]
    result = _query(client, h, k=20, block_text=True)
    for hit in result["results"]:
        if hit["id"] == note:
            assert hit["metadata"]["block_text"] is None
        else:
            text = hit["metadata"]["block_text"]
            assert text.startswith("The ") and text.endswith("\n") and len(text) > len(hit["content"])
            assert hit["content"] in text
    assert "block_text" not in _query(client, h, k=3)["results"][0]["metadata"]


def test_defaults_are_unchanged(api) -> None:
    client, h, _app = api
    _four_docs(client, h, summary="s")
    implicit = _query(client, h, k=6)
    explicit = _query(client, h, k=6, dedupe_blocks=False, segments_only=False, compact=False, block_text=False)
    assert implicit == explicit


def test_recall_hybrid_honours_the_options(api) -> None:
    client, h, _app = api
    _four_docs(client, h, summary="s")
    r = client.post("/api/v1/recall", json={"query": QUERY, "strategy": "hybrid", "k": 4,
                                            "dedupe_blocks": True, "compact": True}, headers=h)
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    pairs = [(x["metadata"]["doc_id"], x["metadata"]["block_ordinal"]) for x in results]
    assert len(pairs) == 4 and len(set(pairs)) == 4
    assert all(x["document_summary"] is None and "tier" not in x["metadata"] for x in results)
