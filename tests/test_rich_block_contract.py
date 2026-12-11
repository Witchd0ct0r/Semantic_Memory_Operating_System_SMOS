from __future__ import annotations

import pytest
from pydantic import ValidationError

from smos.ingest.contract import (
    ContentBlock,
    EquationDetail,
    ExternalHandle,
    FigureDetail,
    IngestionPayload,
    SourceRef,
    TableDetail,
    validate_payload,
)


def _payload(*blocks: ContentBlock) -> IngestionPayload:
    return IngestionPayload(external_handle=ExternalHandle(system="wiki", native_id="doc-1"), blocks=list(blocks))


def _figure(**overrides) -> ContentBlock:
    figure = dict(
        source_ref=SourceRef(location="doc://a", page=12),
        caption="Figure 3 Limit curve",
        description="Line chart, x time in h, y load in N.",
    )
    figure.update(overrides.pop("figure", {}))
    fields = dict(block_type="figure", text="Figure 3 Limit curve. Line chart, x time in h, y load in N.",
                  figure=FigureDetail(**figure))
    fields.update(overrides)
    return ContentBlock(**fields)


def _table(**overrides) -> ContentBlock:
    fields = dict(block_type="table", text="| Test | Limit |\n| A | 1 |\n",
                  table=TableDetail(header_rows=1, rows=[["Test", "Limit"], ["A", "1"]]))
    fields.update(overrides)
    return ContentBlock(**fields)


def _equation(**overrides) -> ContentBlock:
    fields = dict(block_type="equation", text="E = m c^2",
                  equation=EquationDetail(format="latex", source="E = m c^2"))
    fields.update(overrides)
    return ContentBlock(**fields)


def _errors(*blocks: ContentBlock) -> list[str]:
    return validate_payload(_payload(*blocks))


def test_old_payload_unchanged() -> None:
    payload = _payload(ContentBlock(block_type="paragraph", text="Hello world."))
    assert validate_payload(payload) == []
    block = payload.blocks[0]
    assert block.derived is False and block.heading_path == [] and block.quality == []
    assert block.clause is None and block.role is None


def test_figure_is_forced_derived() -> None:
    assert _figure().derived is True
    assert _figure(derived=False).derived is True


def test_valid_table_equation_figure_have_no_errors() -> None:
    table = _table(clause="Table 43", heading_path=["D", "D.1"], role="normative", quality=["table_flattened"])
    assert _errors(table, _equation(clause="D.1"), _figure()) == []


def test_table_block_without_grid_is_allowed() -> None:
    assert _errors(ContentBlock(block_type="table", text="| a | b |\n")) == []


def test_ragged_table_rejected() -> None:
    bad = _table(table=TableDetail(rows=[["a", "b"], ["c"]]))
    errors = _errors(ContentBlock(block_type="paragraph", text="x"), bad)
    assert len(errors) == 1 and errors[0].startswith("blocks[1]:") and "table" in errors[0]


def test_empty_table_rows_rejected() -> None:
    errors = _errors(_table(table=TableDetail(rows=[])))
    assert len(errors) == 1 and errors[0].startswith("blocks[0]:") and "table" in errors[0]


def test_header_rows_beyond_rows_rejected() -> None:
    errors = _errors(_table(table=TableDetail(header_rows=3, rows=[["a"]])))
    assert len(errors) == 1 and "header_rows" in errors[0]


def test_table_object_on_paragraph_rejected() -> None:
    block = ContentBlock(block_type="paragraph", text="x", table=TableDetail(rows=[["a"]]))
    errors = _errors(block)
    assert len(errors) == 1 and errors[0].startswith("blocks[0]:") and "table" in errors[0]


def test_equation_object_on_table_block_rejected() -> None:
    block = _table(equation=EquationDetail(format="latex", source="x"))
    errors = _errors(block)
    assert len(errors) == 1 and "equation" in errors[0]


def test_blank_equation_source_rejected() -> None:
    errors = _errors(_equation(equation=EquationDetail(format="mathml", source="  ")))
    assert len(errors) == 1 and "equation.source" in errors[0]


def test_figure_block_without_figure_object_rejected() -> None:
    errors = _errors(ContentBlock(block_type="figure", text="Figure 1"))
    assert len(errors) == 1 and "figure" in errors[0]


def test_blank_figure_description_rejected() -> None:
    errors = _errors(_figure(figure={"description": " "}))
    assert len(errors) == 1 and "figure.description" in errors[0]


def test_blank_source_ref_location_rejected() -> None:
    errors = _errors(_figure(figure={"source_ref": SourceRef(location=" ")}))
    assert len(errors) == 1 and "source_ref.location" in errors[0]


def test_page_below_one_rejected() -> None:
    errors = _errors(_figure(figure={"source_ref": SourceRef(location="doc://a", page=0)}))
    assert len(errors) == 1 and "page" in errors[0]


def test_region_must_have_four_numbers() -> None:
    errors = _errors(_figure(figure={"source_ref": SourceRef(location="doc://a", region=[1.0, 2.0, 3.0])}))
    assert len(errors) == 1 and "region" in errors[0]


def test_blank_quality_entry_rejected() -> None:
    errors = _errors(ContentBlock(block_type="paragraph", text="x", quality=["ocr", " "]))
    assert len(errors) == 1 and errors[0].startswith("blocks[0]:") and "quality" in errors[0]


def test_bad_role_rejected_by_model() -> None:
    with pytest.raises(ValidationError):
        ContentBlock(block_type="paragraph", text="x", role="shouting")


def test_payload_size_cap_counts_rich_details() -> None:
    from smos.ingest import contract

    cell = "x" * 1000
    big_table = _table(text="t\n", table=TableDetail(rows=[[cell] * 10] * 600))      # 6,000,000 characters in cells only
    errors = _errors(big_table)
    assert any(e.startswith("payload:") and str(contract._MAX_PAYLOAD_CHARS) in e for e in errors)
    big_figure = _figure(text="f\n", figure={"description": "d" * (contract._MAX_PAYLOAD_CHARS + 1)})
    assert any(e.startswith("payload:") for e in _errors(big_figure))
