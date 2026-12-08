from app.models.schemas import Block, BlockKind, ParsedPaper
from app.services.document_enrichment import apply_page, select_pages
from app.services.document_structure import recover_metadata, recover_references


def test_missing_dates_use_identifiers_or_publication_lines_not_cited_years():
    parsed = ParsedPaper(pages=1, blocks=[Block(id="b", page=1, text="Prior work in 2015.")])
    recover_metadata(parsed)
    assert "year" not in parsed.metadata
    recover_metadata(parsed, "1706.03762v7.pdf")
    assert parsed.metadata["year"] == 2017
    assert parsed.metadata["arxiv_id"] == "1706.03762"
    parsed = ParsedPaper(
        pages=1, blocks=[Block(id="b", page=1, text="Proceedings of NAACL-HLT 2019, pages 1–4")]
    )
    recover_metadata(parsed)
    assert parsed.metadata["year"] == 2019
    assert parsed.metadata["year_source"] == "printed_publication_line"


def test_scanned_references_recover_continuations_and_anchors():
    parsed = ParsedPaper(
        pages=4,
        blocks=[
            Block(id="h", page=2, text="References", kind=BlockKind.heading),
            Block(id="r1", page=2, text="[1] Alice Smith. Attention models."),
            Block(id="c", page=2, text="Journal of Research, 2020."),
            Block(id="r3", page=3, text="[3] Bob Jones. Efficient decoding. 2022."),
            Block(id="a", page=4, text="Attention Visualizations"),
        ],
    )
    recover_references(parsed)
    assert [r.index for r in parsed.references] == [1, 3]
    assert parsed.references[0].block_id == "r1"
    assert "Journal of Research" in parsed.references[0].raw
    assert "Visualizations" not in parsed.references[-1].raw
    assert parsed.metadata["reference_gaps"] == [2]


def test_image_structure_is_anchored_bounded_and_idempotent():
    parsed = ParsedPaper(pages=2, blocks=[Block(id="source", page=1, text="original")])
    data = {
        "authors": ["Alice"],
        "items": [
            {"kind": "formula", "text": "y=x", "latex": "y=x", "bbox": [100, 100, 500, 200]},
            {
                "kind": "table",
                "text": "Name Score",
                "cells": [["Name", "Score"], ["A", "9"]],
                "bbox": [100, 300, 900, 600],
            },
            {"kind": "formula", "text": "bad", "bbox": [-1, 0, 100, 100]},
        ],
    }
    assert apply_page(parsed, 1, 600, 800, data) == 2
    assert parsed.blocks[0].text == "original"
    equation = next(b for b in parsed.blocks if b.latex)
    assert equation.bbox == [60, 640, 300, 720]
    assert parsed.metadata["authors"] == ["Alice"]
    apply_page(parsed, 1, 600, 800, data)
    assert len(parsed.blocks) == 3
    assert apply_page(parsed, 2, 600, 800, {"items": 12}) == 0


def test_page_budget_preserves_equation_table_and_bibliography_coverage():
    parsed = ParsedPaper(
        pages=100,
        blocks=[
            Block(id="f", page=4, text="x=y", kind=BlockKind.formula),
            Block(id="t", page=8, text="Model Score", kind=BlockKind.table),
            *[
                Block(id=str(i), page=i, text="[1] Reference", kind=BlockKind.reference)
                for i in [90, 91, 92]
            ],
        ],
    )
    assert select_pages(parsed, 6) == [1, 4, 8, 90, 91, 92]


def test_image_reference_must_be_supported_by_text_on_the_same_page():
    source = "[1] Jimmy Lei Ba, Jamie Ryan Kiros, and Geoffrey Hinton. Layer normalization. 2016."
    parsed = ParsedPaper(
        pages=2,
        blocks=[
            Block(id="source", page=1, text=source),
            Block(id="table", page=2, text="Model BLEU Training Cost ByteNet 23.75"),
        ],
    )
    data = {
        "items": [{"kind": "reference", "text": source, "index": 1, "bbox": [100, 100, 900, 200]}]
    }
    assert apply_page(parsed, 1, 600, 800, data) == 1
    assert len(parsed.references) == 1
    assert apply_page(parsed, 2, 600, 800, data) == 0
    assert parsed.references[0].page == 1
    assert parsed.metadata["structure_rejected_references"] == 1
