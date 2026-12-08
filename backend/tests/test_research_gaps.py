import json

import pytest
from pydantic import BaseModel

from app.agent import executor
from app.agent.router import AgentPlan, PlanStep
from app.agent.tools.base import ToolContext, ToolResult
from app.models.schemas import (
    Block,
    BlockKind,
    DiscoveryHit,
    FutureWorkItem,
    Paper,
    ParsedPaper,
    Reference,
)
from app.services.discovery import collaborative_scores
from app.services.document_structure import recover_references
from app.services.evidence_verification import evaluate_rows
from app.services.novelty import assess
from app.services.reference_discovery import reference_evidence


def test_claim_validation_rejects_wrong_numbers_and_fabricated_quotes():
    sources = ["We train on 8 NVIDIA P100 GPUs for 3.5 days."]
    data = {
        "claims": [{"id": 1, "supported": True, "evidence": [{"citation": 1, "quote": sources[0]}]}]
    }
    assert evaluate_rows(["We train on 8 NVIDIA P100 GPUs."], sources, data)[0]["supported"]
    assert not evaluate_rows(["We train on 16 NVIDIA P100 GPUs."], sources, data)[0]["supported"]
    data["claims"][0]["evidence"][0]["quote"] = "We train on 16 NVIDIA P100 GPUs."
    assert not evaluate_rows(["We train on 16 NVIDIA P100 GPUs."], sources, data)[0]["supported"]


def test_novelty_requires_later_publication_and_literal_abstract_evidence():
    item = FutureWorkItem(
        idea="solve scaling",
        paper_id="p",
        year=2020,
        page=3,
        evidence="We plan to study scalable attention.",
    )
    hit = DiscoveryHit(
        source="openalex",
        title="New research",
        year=2022,
        abstract="Our method solves scalable attention using sparse kernels.",
        url="https://openalex.org/W1",
    )
    data = {"status": "addressed", "matches": [{"index": 0, "quote": hit.abstract}]}
    assert assess(item, [hit], data).validation_status == "addressed"
    hit.year = 2019
    assert assess(item, [hit], data).validation_status == "unconfirmed"
    hit.year = 2022
    data["matches"][0]["quote"] = "Invented solution that is not in this abstract."
    assert assess(item, [hit], data).validation_status == "unconfirmed"


@pytest.mark.asyncio
async def test_novelty_uses_arxiv_when_openalex_is_unavailable(monkeypatch, tmp_path):
    from app.services import novelty
    from app.services.research_state import ResearchState

    database = ResearchState(tmp_path / "research.db")
    item = FutureWorkItem(
        idea="Local attention",
        paper_id="p",
        year=2017,
        page=6,
        evidence="We plan to investigate local self-attention for long sequences.",
    )
    quote = "We introduce local attention for processing long sequences."
    hit = DiscoveryHit(
        source="arxiv",
        title="Later research",
        year=2020,
        abstract=quote,
        url="https://arxiv.org/abs/2004.05150",
    )

    async def unavailable(*args, **kwargs):
        raise RuntimeError("Shared network budget exhausted")

    async def fallback(*args, **kwargs):
        return [hit]

    async def model(messages, **kwargs):
        if '"queries"' in messages[0]["content"]:
            return json.dumps({"queries": [{"index": 0, "query": "local attention"}]})
        return json.dumps({"status": "addressed", "matches": [{"index": 0, "quote": quote}]})

    monkeypatch.setattr(novelty, "future_work_items", lambda *args: [item])
    monkeypatch.setattr(novelty, "state", lambda: database)
    monkeypatch.setattr(novelty, "search_openalex", unavailable)
    monkeypatch.setattr(novelty, "search_arxiv", fallback)
    monkeypatch.setattr(novelty, "chat", model)
    try:
        result = (await novelty.validate_directions(None))[0]
        assert result.validation_status == "addressed"
        assert result.later_evidence[0]["url"] == hit.url
        assert result.later_evidence[0]["quote"] == quote
    finally:
        database.close()


def test_author_year_bibliography_ignores_toc_and_keeps_page_anchors():
    paper = ParsedPaper(
        pages=10,
        blocks=[
            Block(id="toc", page=1, text="Bibliography\nIndex\nIntroduction"),
            Block(
                id="b",
                page=8,
                text=(
                    "Bibliography\nSmith, A. (2020). Attention models. Journal of AI.\n"
                    "Jones, B. (2021). Efficient scaling. Conference on AI."
                ),
            ),
            Block(id="index", page=9, text="Index 9"),
        ],
    )
    recover_references(paper)
    assert len(paper.references) == 2
    assert paper.references[0].title == "Attention models"
    assert paper.references[0].page == 8
    assert paper.references[0].block_id == "b"


def test_reference_quality_uses_body_citation_ranges():
    paper = Paper(
        id="p",
        filename="p.pdf",
        blocks=[
            Block(id="body", page=2, text="These methods [1–2] establish the baseline."),
            Block(id="refs", page=3, text="[3] Bibliography text", kind=BlockKind.reference),
        ],
        references=[Reference(id=str(i), index=i, title=f"Work {i}") for i in range(1, 4)],
    )
    rows = reference_evidence(paper)
    assert rows[0]["body_mentions"] == rows[1]["body_mentions"] == 1
    assert rows[2]["evidence_score"] == 0
    assert rows[0]["anchors"][0]["block_id"] == "body"


def test_collaborative_ranking_aggregates_similar_anonymous_preferences():
    votes = [
        {"user_id": "a", "title": "Attention", "vote": 1},
        {"user_id": "b", "title": "Attention", "vote": 1},
        {"user_id": "b", "title": "Sparse kernels", "vote": 1},
        {"user_id": "c", "title": "Unrelated", "vote": 1},
    ]
    scores = collaborative_scores("a", votes)
    assert scores["sparse kernels"] > 0
    assert "unrelated" not in scores


@pytest.mark.asyncio
async def test_failed_tool_can_replan_without_repeating_successful_side_effects(monkeypatch):
    class Args(BaseModel):
        pass

    class Broken:
        args_model = Args

        async def run(self, args, context):
            return ToolResult(ok=False, summary="source unavailable")

    class Backup:
        args_model = Args

        async def run(self, args, context):
            return ToolResult(
                ok=True,
                data={
                    "answer": "Recovered with library evidence",
                    "model": "test",
                    "grounded": True,
                },
            )

    async def replan(*args):
        return AgentPlan(intent="use library", steps=[PlanStep(tool="backup")])

    monkeypatch.setattr(executor, "REGISTRY", {"broken": Broken(), "backup": Backup()})
    monkeypatch.setattr(executor, "replan_request", replan)
    events = []

    async def emit(event, data):
        events.append(event)

    result = await executor.run_plan(
        AgentPlan(steps=[PlanStep(tool="broken")]), ToolContext(question="research"), emit
    )
    assert result.answer == "Recovered with library evidence"
    assert events.count("tool_start") == 2
    assert "replan" in events
    assert executor._resolve_args(
        {"paper_ids": ["$paper_id"], "nested": {"id": "$hits.0.id"}},
        {"paper_id": "p", "hits": [{"id": "x"}]},
    ) == {"paper_ids": ["p"], "nested": {"id": "x"}}


@pytest.mark.asyncio
async def test_summary_citations_do_not_automatically_verify_new_claims(monkeypatch):
    async def summary(*args, **kwargs):
        return "A newly composed claim"

    from dataclasses import replace

    monkeypatch.setattr(executor, "settings", replace(executor.settings, llm_chain=("test",)))
    monkeypatch.setattr(executor, "chat", summary)
    answer, _, grounded = await executor._compose_answer(
        "question", ["a tool result"], ToolResult(ok=True, summary="done"), [{"quote": "source"}]
    )
    assert answer == "A newly composed claim"
    assert grounded is False
