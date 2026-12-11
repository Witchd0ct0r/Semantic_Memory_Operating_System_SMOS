from __future__ import annotations

TEXT = "The brake caliper bolt torque shall be checked on the calibration fixture."


def _standard(client, h, name: str) -> str:
    sentence = f"{name}: the brake caliper bolt torque shall be checked on the calibration fixture of the rig. "
    body = {"external_handle": {"system": "norms", "native_id": name}, "doc_type": "standard",
            "blocks": [{"block_type": "paragraph", "text": sentence * 25 + "\n"}]}
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "success", r.text
    return r.json()["doc_id"]


def _normative(client, h, **extra) -> list[dict]:
    r = client.post("/api/v1/requirement-context", json={"text": TEXT, "k_per_section": 5, **extra}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["normative"]


def test_without_the_flag_one_block_can_fill_the_section(api) -> None:
    client, h, _app = api
    _standard(client, h, "STD-A")
    _standard(client, h, "STD-B")
    items = _normative(client, h)
    assert len(items) > 2 and len({i["doc_id"] for i in items}) == 2


def test_dedupe_blocks_keeps_one_item_per_block(api) -> None:
    client, h, _app = api
    doc_a, doc_b = _standard(client, h, "STD-A"), _standard(client, h, "STD-B")
    items = _normative(client, h, dedupe_blocks=True)
    assert sorted(i["doc_id"] for i in items) == sorted([doc_a, doc_b])


def test_flag_off_matches_the_default(api) -> None:
    client, h, _app = api
    _standard(client, h, "STD-A")
    assert _normative(client, h) == _normative(client, h, dedupe_blocks=False)
