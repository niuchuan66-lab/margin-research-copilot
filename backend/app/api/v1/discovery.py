from __future__ import annotations

import hashlib
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.models.schemas import DiscoveryHit, DiscoveryRequest, RecommendRequest
from app.services import discovery as discovery_service
from app.services import discovery_tracking as tracking
from app.services.reference_discovery import reference_evidence, resolve_references
from app.services.research_state import state
from app.store import paper_store

router = APIRouter(prefix="/discovery", tags=["discovery"])


@router.post("/search", response_model=list[DiscoveryHit])
async def search(payload: DiscoveryRequest) -> list[DiscoveryHit]:
    return await discovery_service.search(
        payload.query,
        source=payload.source,
        limit=payload.limit,
    )


@router.post("/recommend", response_model=list[DiscoveryHit])
async def recommend(payload: RecommendRequest) -> list[DiscoveryHit]:
    return await discovery_service.recommend(
        payload.paper_ids, limit=payload.limit, user_id=payload.user_id
    )


class FeedbackRequest(BaseModel):
    user_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    title: str = Field(min_length=1, max_length=500)
    vote: Literal[-1, 0, 1]


@router.post("/feedback")
def feedback(payload: FeedbackRequest):
    key = payload.user_id + ":" + hashlib.sha256(payload.title.lower().encode()).hexdigest()
    if payload.vote == 0:
        state().delete("feedback", key)
    else:
        state().put("feedback", key, payload.model_dump())
    return {"saved": True}


class SubscriptionRequest(BaseModel):
    user_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    query: str = Field(min_length=2, max_length=300)
    interval_hours: Literal[12, 24, 48] = 24


@router.get("/subscriptions")
def subscriptions(user_id: str = Query(pattern=r"^[A-Za-z0-9_-]{1,64}$")):
    return tracking.list_subscriptions(user_id)


@router.post("/subscriptions")
async def subscribe(payload: SubscriptionRequest):
    try:
        return tracking.subscribe(payload.user_id, payload.query.strip(), payload.interval_hours)
    except ValueError as exc:
        raise HTTPException(429, str(exc)) from exc


@router.post("/subscriptions/{subscription_id}/refresh")
async def refresh(subscription_id: str, user_id: str):
    try:
        return await tracking.refresh(subscription_id, user_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.delete("/subscriptions/{subscription_id}")
@router.post("/subscriptions/{subscription_id}/cancel")
def unsubscribe(subscription_id: str, user_id: str):
    item = state().get("subscriptions", subscription_id)
    if item is None or item["user_id"] != user_id:
        raise HTTPException(404, "追踪主题不存在")
    state().delete("subscriptions", subscription_id)
    return {"deleted": True}


@router.post("/refresh-due")
async def refresh_due():
    return await tracking.refresh_due()


@router.get("/references/{paper_id}")
def references(paper_id: str):
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(404, "论文不存在")
    return reference_evidence(paper)


@router.post("/references/{paper_id}/resolve")
async def resolve(paper_id: str, require_evidence: bool = True):
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(404, "论文不存在")
    return await resolve_references(paper, require_evidence=require_evidence)


class ImportRequest(BaseModel):
    title: str = Field(default="", max_length=500)
    arxiv_id: str | None = Field(default=None, max_length=40)


@router.post("/import")
async def import_paper(payload: ImportRequest):
    from app.agent.tools.arxiv import ArxivDownloadArgs, ArxivDownloadTool
    from app.agent.tools.base import ToolContext

    result = await ArxivDownloadTool().run(
        ArxivDownloadArgs(title=payload.title or None, arxiv_id=payload.arxiv_id),
        ToolContext(question="下载论文并入库"),
    )
    if not result.ok:
        raise HTTPException(502, result.summary)
    return {"summary": result.summary, **result.data}
