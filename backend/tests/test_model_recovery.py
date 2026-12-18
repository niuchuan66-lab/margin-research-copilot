import asyncio

import httpx
import pytest

from app.core.config import runtime_chain
from app.services import llm, qa
from app.services.indexing import Chunk


def test_first_probe_on_a_new_host_and_cache_expiry(monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    now = 8.0
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    chain = runtime_chain({"LLM_PROVIDER": "modelscope", "MODELSCOPE_API_KEY": "test"})
    client = httpx.Client
    monkeypatch.setattr(llm, "settings", replace(llm.settings, llm_chain=chain))
    monkeypatch.setattr(llm, "_availability", {"state": "unknown", "checked_at": 0.0})
    monkeypatch.setattr(llm, "_circuits", {})
    monkeypatch.setattr(llm, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(llm.httpx, "Client", lambda: client(transport=httpx.MockTransport(handler)))
    assert llm.service_status()["state"] == "unknown" and not calls
    assert llm.probe()[0] == chain[0].name
    assert llm.service_status()["state"] == "ready"
    now += 29
    assert llm.probe()[0] == chain[0].name and len(calls) == 1
    now += 1
    assert llm.probe()[0] == chain[0].name and len(calls) == 2


def test_same_host_fallbacks():
    env = {"LLM_PROVIDER": "modelscope", "MODELSCOPE_API_KEY": "test"}
    primary, backup = runtime_chain(env)
    assert primary.model != backup.model and primary.base_url == backup.base_url
    assert len(runtime_chain({**env, "MODELSCOPE_MODEL": "retired"})) == 3
    assert len(runtime_chain({**env, "MODELSCOPE_BASE_URL": "https://custom.test"})) == 1
    assert len(runtime_chain({**env, "MODELSCOPE_FALLBACK_MODELS": ""})) == 1


@pytest.mark.asyncio
async def test_retired_model_and_recovery(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.content)
        if len(calls) == 1:
            return httpx.Response(400)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    chain = runtime_chain({"LLM_PROVIDER": "modelscope", "MODELSCOPE_API_KEY": "test"})
    monkeypatch.setattr(llm, "_availability", {})
    monkeypatch.setattr(llm, "_circuits", {})
    from dataclasses import replace

    monkeypatch.setattr(llm, "settings", replace(llm.settings, llm_chain=chain))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(llm, "_client", lambda: (client, asyncio.Semaphore(1)))
        assert await llm.chat([]) == "ok"
        assert llm.service_status()["model"] == chain[1].model
        assert await llm.chat([]) == "ok"
        assert len(calls) == 3 and calls[1] == calls[2]
        assert not llm.service_status()["reason"]


def test_extractive_hardware_preserves_exact_evidence():
    chunk = Chunk("c", "p", "demo", 4, "b", "We trained on 16 NVIDIA A100 GPUs.", None)
    assert qa._extractive_answer("GPU 型号", [(chunk, 1)]).endswith("[1] " + chunk.text)
    assert "P100" not in qa._extractive_answer("GPU 型号", [(chunk, 1)])
