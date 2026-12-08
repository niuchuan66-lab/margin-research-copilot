"""Persistent opt-in topic subscriptions with explicit refresh and cron support."""

import asyncio
import time
import uuid

from app.services.discovery import search_arxiv
from app.services.research_state import state

_task = None
_refresh_slots = asyncio.Semaphore(2)


def list_subscriptions(user_id):
    return [s for s in state().list("subscriptions") if s["user_id"] == user_id]


def subscribe(user_id, query, interval_hours=24):
    existing = list_subscriptions(user_id)
    match = next((s for s in existing if s["query"].lower() == query.lower()), None)
    if match:
        return match
    if len(existing) >= 4 or len(state().list("subscriptions")) >= 32:
        raise ValueError("追踪主题数量已达上限，请先取消不需要的主题")
    item = {
        "id": uuid.uuid4().hex[:16],
        "user_id": user_id,
        "query": query,
        "interval_hours": interval_hours,
        "last_run": 0,
        "results": [],
        "error": None,
    }
    return state().put("subscriptions", item["id"], item)


async def refresh(subscription_id, user_id=None):
    async with _refresh_slots:
        item = state().get("subscriptions", subscription_id)
        if item is None or (user_id is not None and item["user_id"] != user_id):
            raise ValueError("追踪主题不存在")
        item.update(last_run=time.time(), error=None)
        state().put("subscriptions", subscription_id, item)
        try:
            hits = await search_arxiv(item["query"], 10, newest=True)
            item["results"] = [h.model_dump() for h in hits]
        except Exception:
            item["error"] = "学术源暂不可用，已保留上次结果，稍后可重试"
        # A cancelled subscription must not be recreated by an in-flight fetch.
        if state().get("subscriptions", subscription_id) is not None:
            state().put("subscriptions", subscription_id, item)
        return item


async def refresh_due(limit=8):
    now = time.time()
    due = [
        s
        for s in state().list("subscriptions")
        if now - s["last_run"] >= s["interval_hours"] * 3600
    ]
    due.sort(key=lambda s: s["last_run"])
    values = await asyncio.gather(*(refresh(s["id"]) for s in due[:limit]), return_exceptions=True)
    return {
        "refreshed": sum(isinstance(v, dict) for v in values),
        "remaining": max(0, len(due) - limit),
    }


def start():
    global _task
    if _task is None:
        _task = asyncio.create_task(_loop())


async def _loop():
    while True:
        try:
            await refresh_due()
        except Exception:
            pass
        await asyncio.sleep(60)


async def stop():
    global _task
    if _task is not None:
        _task.cancel()
        await asyncio.gather(_task, return_exceptions=True)
        _task = None
