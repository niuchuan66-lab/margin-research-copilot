import pytest

from app.models.schemas import Block, BlockKind, ParsedPaper
from app.services.document_structure import recover_references
from app.services.reference_repair import _insert, _regions


def example():
    paper = ParsedPaper(
        pages=2,
        blocks=[
            Block(id="h", page=1, text="References", kind=BlockKind.heading),
            Block(id="r1", page=1, text="[1] A. First real entry. 2019.", bbox=[10, 45, 480, 56]),
            Block(
                id="tail",
                page=2,
                text="Proceedings of the conference, 2020.",
                bbox=[10, 660, 400, 670],
            ),
            Block(
                id="r3", page=2, text="[3] B. Another real entry. 2022.", bbox=[10, 620, 500, 635]
            ),
            Block(id="formula", page=2, text="y = ax", kind="formula", latex="y=ax"),
        ],
    )
    recover_references(paper)
    return paper


@pytest.mark.parametrize("label,score", [("2", 0.8), ("3", 0.99), ("21", 0.99)])
def test_reject_unconfirmed_marker(label, score):
    paper = example()
    assert not _insert(
        paper,
        2,
        2,
        [(f"[{label}] Ada Lovelace. Actual printed title.", score, [10, 675, 400, 685])],
    )
    assert paper.metadata["reference_gaps"] == [2]


def test_anchored_repair_keeps_continuation_across_pages():
    paper = example()
    assert len(list(_regions(paper))) == 2
    assert _insert(
        paper, 2, 1, [("[2] Ada Lovelace. Actual printed title.", 0.98, [10, 20, 400, 32])]
    )
    recover_references(paper)
    assert [r.index for r in paper.references] == [1, 2, 3]
    assert paper.references[1].page == 1
    assert paper.references[1].bbox == [10, 20, 400, 32]
    assert "Proceedings" in paper.references[1].raw
    assert not list(_regions(paper))
    assert paper.blocks[-1].latex == "y=ax"


def test_scan_rebuild_preserves_equations_tables_and_captions():
    paper = example()
    samples = [
        Block(id="fig", page=1, text="Figure 1: diagram", kind="figure_caption"),
        Block(id="eq", page=1, text="x=1", kind="formula", latex="x=1"),
        Block(id="tbl", page=1, text="Score", kind="table", cells=[["score"], ["24.6"]]),
    ]
    paper.blocks[:0] = samples
    original = [b.model_dump() for b in samples]
    assert _insert(paper, 2, 1, [("[2] Ada Lovelace. Printed title.", 0.98, [10, 20, 400, 32])])
    assert [b.model_dump() for b in paper.blocks[:3]] == original
