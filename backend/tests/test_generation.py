"""Regression coverage for first-token delivery, failover and bounded generation."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import LLMProvider
from app.services import llm, qa
from app.services.indexing import Chunk


@pytest.fixture(autouse=True)
def reset_generation(monkeypatch):
    monkeypatch.setattr(llm, "_circuits", {})
    monkeypatch.setattr(llm, "_availability", {"state": "unknown", "checked_at": 0})


def configure(monkeypatch, client, *, total=0.5, attempt=0.2):
    providers = (
        LLMProvider("first", "https://first.test/v1", "fake1", "m1"),
        LLMProvider("second", "https://second.test/v1", "fake2", "m2"),
    )
    monkeypatch.setattr(
        llm,
        "settings",
        SimpleNamespace(
            llm_chain=providers,
            llm_timeout=attempt,
            llm_total_timeout=total,
        ),
    )
    monkeypatch.setattr(llm, "_client", lambda: (client, asyncio.Semaphore(2)))


def delta(text):
    return ("data: " + json.dumps({"choices": [{"delta": {"content": text}}]}) + "\n\n").encode()


class GatedStream(httpx.AsyncByteStream):
    def __init__(self, gate):
        self.gate = gate

    async def __aiter__(self):
        yield delta("first")
        await self.gate.wait()
        yield delta("second")
        yield b"data: [DONE]\n\n"


@pytest.mark.asyncio
async def test_first_token_arrives_before_generation_finishes(monkeypatch):
    gate = asyncio.Event()

    async def handler(request):
        return httpx.Response(200, stream=GatedStream(gate))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        configure(monkeypatch, client)
        stream = llm.stream_chat([])
        assert await asyncio.wait_for(anext(stream), 0.1) == "first"
        assert not gate.is_set()
        gate.set()
        assert [text async for text in stream] == ["second"]
        assert llm.last_call().provider == "first"


@pytest.mark.asyncio
async def test_stream_can_fail_over_before_first_token(monkeypatch):
    calls = []

    async def handler(request):
        calls.append(request.url.host)
        if request.url.host == "first.test":
            return httpx.Response(429)
        return httpx.Response(200, content=delta("backup") + b"data: [DONE]\n\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        configure(monkeypatch, client)
        assert [s async for s in llm.stream_chat([])] == ["backup"]
        assert calls == ["first.test", "second.test"]
        assert llm.last_call().model == "m2"


class BrokenStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield delta("partial")
        raise httpx.ReadError("disconnected")


@pytest.mark.asyncio
async def test_partial_stream_is_never_joined_to_another_model(monkeypatch):
    calls = []

    async def handler(request):
        calls.append(request.url.host)
        return httpx.Response(200, stream=BrokenStream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        configure(monkeypatch, client)
        stream = llm.stream_chat([])
        assert await anext(stream) == "partial"
        with pytest.raises(llm.StreamInterrupted):
            await anext(stream)
        assert calls == ["first.test"]


@pytest.mark.asyncio
async def test_slow_primary_leaves_time_for_backup(monkeypatch):
    async def handler(request):
        if request.url.host == "first.test":
            await asyncio.sleep(5)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        configure(monkeypatch, client, total=0.15, attempt=0.04)
        assert await llm.chat([]) == "ok"
        assert llm.last_call().provider == "second"


@pytest.mark.asyncio
async def test_queue_wait_is_included_in_generation_deadline(monkeypatch):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as client:
        configure(monkeypatch, client, total=0.04)
        monkeypatch.setattr(llm, "_client", lambda: (client, asyncio.Semaphore(0)))
        start = time.monotonic()
        assert await llm.chat([]) is None
        assert time.monotonic() - start < 0.3


@pytest.mark.asyncio
async def test_open_circuit_stops_repeated_failed_calls(monkeypatch):
    calls = []

    async def handler(request):
        calls.append(request.url.host)
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        configure(monkeypatch, client)
        for _ in range(4):
            assert await llm.chat([]) is None
        assert len(calls) == 6  # 3 failures per endpoint, then cooldown


@pytest.mark.asyncio
async def test_no_evidence_does_not_call_the_model(monkeypatch):
    async def unexpected(*args, **kwargs):
        raise AssertionError("no evidence must not generate facts")

    monkeypatch.setattr(qa, "chat", unexpected)
    response = await qa.answer_from_hits("missing fact", [])
    assert not response.grounded
    assert response.model == "extractive-fallback"


@pytest.mark.asyncio
async def test_stream_reports_partial_failure_as_unverified(monkeypatch):
    chunk = Chunk(
        id="p:b",
        paper_id="p",
        paper_title="P",
        page=1,
        block_id="b",
        text="retrieved evidence " * 5,
        bbox=None,
    )
    monkeypatch.setattr(qa, "retrieve_hits", lambda *a: [(chunk, 1)])

    async def broken(*a, **kw):
        yield "partial [1]"
        raise llm.StreamInterrupted("interrupted")

    monkeypatch.setattr(qa, "stream_chat", broken)
    events = [event async for event in qa.stream_answer("q")]
    assert [e["data"]["text"] for e in events if e["event"] == "token"] == ["partial [1]"]
    assert any(e["event"] == "error" for e in events)
    assert events[-1]["data"]["grounded"] is False
