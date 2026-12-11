from __future__ import annotations

from smos.admin import tokens

HEADING = "D.1 What shall apply\n"
PARA = "The load shall not exceed 5 N, e. g. under test A. The rig must be calibrated. Notes follow.\n"
EXAMPLE = "In this example the part shall be red.\n"
GERMAN = "Der Wert darf nicht überschritten werden. Der Prüfling muss kalibriert werden.\n"
FIGURE_TEXT = "Figure 1 Curve. The curve shall rise.\n"
PLAIN = "Nothing is stated here about marshall rules or shallow water.\n"
EQUATION = "x must hold\n"
BLOCKS = [
    {"block_type": "heading", "text": HEADING, "heading_level": 2, "clause": "D.1"},
    {"block_type": "paragraph", "text": PARA, "clause": "D.1.1", "role": "normative", "heading_path": ["D", "D.1"]},
    {"block_type": "paragraph", "text": EXAMPLE, "clause": "D.1.2", "role": "example"},
    {"block_type": "paragraph", "text": GERMAN, "clause": "D.1.3", "role": "normative"},
    {"block_type": "figure", "text": FIGURE_TEXT, "clause": "Figure 1",
     "figure": {"source_ref": {"location": "doc://norm", "page": 2}, "caption": "Figure 1 Curve",
                "description": "The curve shall rise."}},
    {"block_type": "paragraph", "text": PLAIN},
    {"block_type": "equation", "text": EQUATION, "equation": {"format": "latex", "source": "x"}},
]
TEXTS = {1: PARA, 2: EXAMPLE, 3: GERMAN}


def _post(client, h) -> str:
    body = {"external_handle": {"system": "s", "native_id": "O1"}, "blocks": BLOCKS}
    r = client.post("/api/v1/documents", json=body, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "success", r.text
    return r.json()["doc_id"]


def _get(client, h, doc_id: str, **params):
    return client.get(f"/api/v1/nodes/{doc_id}/obligations", params=params, headers=h)


def test_finds_english_and_german_obligations_with_exact_offsets(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    data = _get(client, h, doc_id).json()
    assert data["total"] == 5 and data["complete"] is True and data["document_hash"]
    found = [(o["ordinal"], o["modal"]) for o in data["obligations"]]
    assert found == [(1, "shall"), (1, "must"), (2, "shall"), (3, "darf nicht"), (3, "muss")]
    for o in data["obligations"]:
        assert TEXTS[o["ordinal"]][o["char_start"]:o["char_end"]] == o["sentence"]
        assert o["sentence"] == o["sentence"].strip()
    first = data["obligations"][0]
    assert first["sentence"] == "The load shall not exceed 5 N, e. g. under test A."          # "e. g." did not split it
    assert (first["clause"], first["role"], first["heading_path"], first["block_type"]) == (
        "D.1.1", "normative", ["D", "D.1"], "paragraph")


def test_headings_equations_derived_blocks_and_partial_words_are_skipped(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    ordinals = {o["ordinal"] for o in _get(client, h, doc_id).json()["obligations"]}
    assert ordinals == {1, 2, 3}                                  # not the heading 0, figure 4, "marshall" 5, equation 6


def test_role_filter_and_ordinals(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    normative = _get(client, h, doc_id, role="normative").json()
    assert {o["ordinal"] for o in normative["obligations"]} == {1, 3} and normative["total"] == 4
    both = _get(client, h, doc_id, role=["normative", "example"]).json()
    assert both["total"] == 5
    assert [o["modal"] for o in _get(client, h, doc_id, ordinals="3").json()["obligations"]] == ["darf nicht", "muss"]


def test_paging_keeps_a_stable_total(api) -> None:
    client, h, _app = api
    doc_id = _post(client, h)
    page = _get(client, h, doc_id, limit=2, offset=1).json()
    assert page["total"] == 5 and [(o["ordinal"], o["modal"]) for o in page["obligations"]] == [(1, "must"), (2, "shall")]
    assert _get(client, h, doc_id, limit=0).status_code == 422


def test_unknown_node_bad_ordinals_and_missing_blocks(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    assert _get(client, h, "nope").status_code == 404
    assert _get(client, h, f"{doc_id}:section:0").status_code == 404
    assert _get(client, h, doc_id, ordinals="a").status_code == 400
    app.state.store.delete_blocks(doc_id)
    empty = _get(client, h, doc_id).json()
    assert empty["obligations"] == [] and empty["total"] == 0


def test_read_only_token_and_no_token(api) -> None:
    client, h, app = api
    doc_id = _post(client, h)
    _id, read_only = tokens.create_token(app.state.admin_db, "ro", scope="read")
    ok = client.get(f"/api/v1/nodes/{doc_id}/obligations", headers={"Authorization": f"Bearer {read_only}"})
    assert ok.status_code == 200 and ok.json()["total"] == 5
    assert client.get(f"/api/v1/nodes/{doc_id}/obligations").status_code == 401
