import asyncio

import pytest

from app.models.schemas import DiscoveryHit
from app.services import discovery_tracking as service
from app.services.research_state import ResearchState


@pytest.mark.asyncio
async def test_topic_preferences_are_separate_and_refresh_survives_source_failure(
    monkeypatch, tmp_path
):
    database = ResearchState(tmp_path / "research.db")
    monkeypatch.setattr(service, "state", lambda: database)
    monkeypatch.setattr(service, "_refresh_slots", asyncio.Semaphore(2))

    async def search(query, limit, *, newest=False):
        assert newest
        return [DiscoveryHit(source="arxiv", title="New paper")]

    monkeypatch.setattr(service, "search_arxiv", search)
    item = service.subscribe("alice", "sparse attention")
    assert service.list_subscriptions("bob") == []
    assert service.subscribe("alice", "sparse attention")["id"] == item["id"]
    result = await service.refresh(item["id"], "alice")
    assert result["results"][0]["title"] == "New paper"

    async def unavailable(*args, **kwargs):
        raise OSError("source unavailable")

    monkeypatch.setattr(service, "search_arxiv", unavailable)
    result = await service.refresh(item["id"], "alice")
    assert result["error"]
    assert result["results"][0]["title"] == "New paper"
    database.conn.close()


@pytest.mark.asyncio
async def test_cancelling_topic_during_refresh_does_not_recreate_it(monkeypatch, tmp_path):
    database = ResearchState(tmp_path / "research.db")
    monkeypatch.setattr(service, "state", lambda: database)
    monkeypatch.setattr(service, "_refresh_slots", asyncio.Semaphore(2))
    waiting, release = asyncio.Event(), asyncio.Event()

    async def search(*args, **kwargs):
        waiting.set()
        await release.wait()
        return []

    monkeypatch.setattr(service, "search_arxiv", search)
    item = service.subscribe("alice", "attention")
    task = asyncio.create_task(service.refresh(item["id"], "alice"))
    await waiting.wait()
    database.delete("subscriptions", item["id"])
    release.set()
    await task
    assert service.list_subscriptions("alice") == []
    database.conn.close()
