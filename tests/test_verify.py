from __future__ import annotations

from smos.admin import tokens

PARA = "Die Last darf 5 N nicht überschreiten, d. h.\nα ≤ 5 N für alle Prüflinge.\n"
BLOCKS = [
    {"block_type": "heading", "text": "D.1 Limits\n", "heading_level": 2},
    {"block_type": "paragraph", "text": PARA},
    {"block_type": "equation", "text": "α ≤ β\n", "equation": {"format": "latex", "source": "\alpha \le \beta"}},
    {"block_type": "figure", "text": "Figure 3 Limit curve. Line chart of load over time in hours.\n",
     "figure": {"source_ref": {"location": "doc://norm", "page": 4}, "caption": "Figure 3 Limit curve",
                "description": "Line chart of load over time in hours."}},
]


def _post(client, h, native_id: str = "V1") -> str:
    body = {"external_handle": {"system": "s", "native_id": native_id}, "blocks": BLOCKS}
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "success", r.text
    return r.json()["doc_id"]


def _verify(client, h, checks: list[dict]):
    return client.post("/api/v1/verify", json={"checks": checks}, headers=h)


def _one(client, h, doc_id: str, ordinal: int, quote: str) -> dict:
    r = _verify(client, h, [{"doc_id": doc_id, "ordinal": ordinal, "quote": quote}])
    assert r.status_code == 200, r.text
    return r.json()["results"][0]


def test_exact_quote_reports_its_range(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    quote = "nicht überschreiten, d. h.\nα ≤ 5 N"
    result = _one(client, h, doc_id, 1, quote)
    assert result["status"] == "exact" and result["doc_id"] == doc_id and result["ordinal"] == 1
    assert PARA[result["char_start"]:result["char_end"]] == quote and result["document_hash"]


def test_line_break_difference_is_reported_as_normalized(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    result = _one(client, h, doc_id, 1, "nicht überschreiten, d. h. α ≤ 5 N")
    assert result["status"] == "whitespace_normalized"
    assert PARA[result["char_start"]:result["char_end"]] == "nicht überschreiten, d. h.\nα ≤ 5 N"
    assert _one(client, h, doc_id, 1, "  Die   Last darf 5 N  ")["status"] == "whitespace_normalized"


def test_changed_word_is_not_found(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    assert _one(client, h, doc_id, 1, "Die Last darf 7 N nicht überschreiten")["status"] == "not_found"


def test_no_unicode_folding(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    assert _one(client, h, doc_id, 2, "α ≤ β")["status"] == "exact"
    assert _one(client, h, doc_id, 2, "\U0001D6FC ≤ \U0001D6FD")["status"] == "not_found"      # mathematical italic alpha, beta


def test_derived_block_is_refused_even_when_the_quote_is_present(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    assert _one(client, h, doc_id, 3, "Line chart of load over time")["status"] == "derived"


def test_unknown_blocks_say_why(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    assert _one(client, h, doc_id, 9, "Die Last")["reason"] == "unknown ordinal"
    gone = _one(client, h, "nope", 0, "Die Last")
    assert gone["status"] == "unknown_block" and gone["reason"] == "unknown document" and gone["document_hash"] is None
    app.state.store.delete_blocks(doc_id)
    assert _one(client, h, doc_id, 1, "Die Last")["reason"] == "no stored blocks"


def test_results_keep_input_order_across_documents(api) -> None:
    client, h, _app = api
    first, second = _post(client, h, "V1"), _post(client, h, "V2")
    checks = [{"doc_id": second, "ordinal": 1, "quote": "Die Last"}, {"doc_id": first, "ordinal": 9, "quote": "x"},
              {"doc_id": first, "ordinal": 1, "quote": "Prüflinge."}]
    results = _verify(client, h, checks).json()["results"]
    assert [(r["doc_id"], r["ordinal"], r["status"]) for r in results] == [
        (second, 1, "exact"), (first, 9, "unknown_block"), (first, 1, "exact")]


def test_request_limits_and_auth(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    ok = {"doc_id": doc_id, "ordinal": 1, "quote": "Die Last"}
    assert _verify(client, h, []).status_code == 422
    assert _verify(client, h, [ok] * 201).status_code == 422
    assert _verify(client, h, [ok] * 200).status_code == 200
    assert _verify(client, h, [{**ok, "quote": "   \n "}]).status_code == 422
    assert _verify(client, h, [{**ok, "quote": ""}]).status_code == 422
    assert _verify(client, h, [{**ok, "ordinal": -1}]).status_code == 422
    assert client.post("/api/v1/verify", json={"checks": [ok]}).status_code == 401
    _id, read_only = tokens.create_token(app.state.admin_db, "ro", scope="read")
    assert _verify(client, {"Authorization": f"Bearer {read_only}"}, [ok]).status_code == 200
