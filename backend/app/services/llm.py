"""Bounded OpenAI-compatible generation, streaming and provider failover."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

import httpx

from app.core.config import LLMProvider, settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CallInfo:
    provider: str | None = None
    model: str = "extractive-fallback"
    reason: str | None = None


_last_call: ContextVar[CallInfo | None] = ContextVar("llm_call", default=None)
_clients: WeakKeyDictionary = WeakKeyDictionary()
_circuits: dict[tuple[str, str], tuple[int, float]] = {}
_availability: dict[str, Any] = {"state": "unknown", "checked_at": 0.0}


class StreamInterrupted(RuntimeError):
    """A partially delivered answer must never be joined to another provider."""


def last_call() -> CallInfo:
    return _last_call.get() or CallInfo()


def service_status() -> dict[str, Any]:
    if not settings.llm_chain:
        return {"state": "unconfigured", "provider": None, "latency_ms": None}
    state = dict(_availability)
    if time.monotonic() - state.get("checked_at", 0) > 60:
        state["state"] = "unknown"
    return state


def _client() -> tuple[httpx.AsyncClient, asyncio.Semaphore]:
    loop = asyncio.get_running_loop()
    if loop not in _clients:
        _clients[loop] = (
            httpx.AsyncClient(limits=httpx.Limits(max_connections=16)),
            asyncio.Semaphore(max(1, getattr(settings, "llm_concurrency", 6))),
        )
    return _clients[loop]


async def close_client() -> None:
    pair = _clients.pop(asyncio.get_running_loop(), None)
    if pair:
        await pair[0].aclose()


def _available(provider: LLMProvider) -> bool:
    return _circuits.get((provider.base_url, provider.model), (0, 0))[1] <= time.monotonic()


def _success(provider: LLMProvider, latency_ms: float) -> None:
    _circuits.pop((provider.base_url, provider.model), None)
    _last_call.set(CallInfo(provider.name, provider.model))
    _availability.update(
        state="ready",
        provider=provider.name,
        model=provider.model,
        reason=None,
        latency_ms=round(latency_ms, 1),
        checked_at=time.monotonic(),
    )


def _reason(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return {
            400: "model_request",
            401: "auth",
            403: "auth",
            404: "model_request",
            429: "rate_limit",
        }.get(exc.response.status_code, "upstream")
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, httpx.TransportError):
        return "transport"
    return "upstream"


def _failure(provider: LLMProvider, exc: Exception) -> None:
    key = (provider.base_url, provider.model)
    failures = _circuits.get(key, (0, 0))[0] + 1
    reason = _reason(exc)
    # Do not repeatedly hit a retired model or an exhausted endpoint.
    cooldown = (
        120
        if reason in {"auth", "model_request"}
        else (30 if failures >= 3 or reason == "rate_limit" else 0)
    )
    _circuits[key] = (failures, time.monotonic() + cooldown)
    # Exception text can contain upstream URLs or payloads. Keep logs bounded.
    logger.warning("LLM provider %s failed (%s)", provider.name, type(exc).__name__)


def _unavailable(reason: str) -> None:
    _last_call.set(CallInfo(reason=reason))
    _availability.update(
        state="unavailable",
        provider=None,
        model=None,
        reason=reason,
        latency_ms=None,
        checked_at=time.monotonic(),
    )


def _payload(
    model: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    *,
    provider: LLMProvider | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if provider and provider.name == "modelscope" and model.lower().startswith("qwen/"):
        thinking = getattr(settings, "llm_enable_thinking", False)
        payload["enable_thinking"] = thinking
        payload["chat_template_kwargs"] = {"enable_thinking": thinking}
    return payload


def _budget(deadline: float, remaining_providers: int, timeout: float | None = None) -> float:
    remaining = max(0.001, deadline - time.monotonic())
    return min(max(0.01, timeout or settings.llm_timeout), remaining / max(1, remaining_providers))


async def chat(
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.1,
    max_tokens: int = 2000,
    timeout: float | None = None,
) -> str | None:
    _last_call.set(CallInfo(reason="not_configured"))
    providers = [p for p in settings.llm_chain if _available(p)]
    if not providers:
        return None
    total = max(0.01, timeout or getattr(settings, "llm_total_timeout", 30.0))
    reason = "timeout"
    deadline = time.monotonic() + total
    try:
        client, semaphore = _client()
    except (ImportError, ValueError, httpx.HTTPError):
        _unavailable("transport_unavailable")
        return None
    try:
        async with asyncio.timeout(total), semaphore:
            for i, provider in enumerate(providers):
                budget = _budget(deadline, len(providers) - i, timeout)
                started = time.monotonic()
                try:
                    async with asyncio.timeout(budget):
                        response = await client.post(
                            f"{provider.base_url.rstrip('/')}/chat/completions",
                            headers={"Authorization": f"Bearer {provider.api_key}"},
                            json=_payload(
                                provider.model, messages, temperature, max_tokens, provider=provider
                            ),
                            timeout=budget,
                        )
                        response.raise_for_status()
                        content = response.json()["choices"][0]["message"]["content"]
                        if not isinstance(content, str) or not content.strip():
                            raise ValueError("empty completion")
                    _success(provider, (time.monotonic() - started) * 1000)
                    return content
                except Exception as exc:
                    reason = _reason(exc)
                    _failure(provider, exc)
    except TimeoutError:
        pass
    _unavailable(reason)
    return None


async def stream_chat(
    messages: list[dict[str, Any]], *, temperature: float = 0.1, max_tokens: int = 2000
) -> AsyncIterator[str]:
    _last_call.set(CallInfo(reason="not_configured"))
    providers = [p for p in settings.llm_chain if _available(p)]
    if not providers:
        return
    total = max(0.01, getattr(settings, "llm_total_timeout", 30.0))
    reason = "timeout"
    deadline = time.monotonic() + total
    try:
        client, semaphore = _client()
    except (ImportError, ValueError, httpx.HTTPError):
        _unavailable("transport_unavailable")
        return
    delivered = False
    try:
        async with asyncio.timeout(total), semaphore:
            for i, provider in enumerate(providers):
                budget = _budget(deadline, len(providers) - i)
                started = time.monotonic()
                complete = False
                try:
                    async with asyncio.timeout(budget):
                        async with client.stream(
                            "POST",
                            f"{provider.base_url.rstrip('/')}/chat/completions",
                            headers={"Authorization": f"Bearer {provider.api_key}"},
                            json={
                                **_payload(
                                    provider.model,
                                    messages,
                                    temperature,
                                    max_tokens,
                                    provider=provider,
                                ),
                                "stream": True,
                            },
                            timeout=budget,
                        ) as response:
                            response.raise_for_status()
                            async for line in response.aiter_lines():
                                if not line.startswith("data:"):
                                    continue
                                data = line[5:].strip()
                                if data == "[DONE]":
                                    complete = True
                                    break
                                if not data:
                                    continue
                                event = json.loads(data)
                                if event.get("error"):
                                    raise ValueError("upstream stream error")
                                for choice in event.get("choices", []):
                                    text = choice.get("delta", {}).get("content")
                                    if isinstance(text, str) and text:
                                        delivered = True
                                        _success(provider, (time.monotonic() - started) * 1000)
                                        yield text
                                    if choice.get("finish_reason") is not None:
                                        complete = True
                            if not complete or not delivered:
                                raise ValueError("incomplete completion")
                    return
                except Exception as exc:
                    reason = _reason(exc)
                    _failure(provider, exc)
                    if delivered:
                        info = last_call()
                        _unavailable("stream_interrupted")
                        _last_call.set(CallInfo(info.provider, info.model, "stream_interrupted"))
                        raise StreamInterrupted("回答生成中断，请重试。") from exc
    except TimeoutError as exc:
        if delivered:
            raise StreamInterrupted("回答生成超时，请重试。") from exc
    _unavailable(reason)


def probe(timeout: float = 8.0) -> tuple[str | None, float | None]:
    """Explicit deep probe, cached for 30s; normal health checks never spend tokens."""
    if not settings.llm_chain:
        return None, None
    # A fresh host can have a monotonic clock below 30s before the first probe.
    if (
        _availability.get("state") in {"ready", "unavailable"}
        and time.monotonic() - _availability.get("checked_at", 0) < 30
    ):
        return _availability.get("provider"), _availability.get("latency_ms")
    deadline = time.monotonic() + timeout
    try:
        client = httpx.Client()
    except (ImportError, ValueError, httpx.HTTPError):
        _unavailable("transport_unavailable")
        return None, None
    reason = "timeout"
    providers = [p for p in settings.llm_chain if _available(p)] or settings.llm_chain
    with client:
        for i, provider in enumerate(providers):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            budget = remaining / (len(providers) - i)
            started = time.monotonic()
            try:
                response = client.post(
                    f"{provider.base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {provider.api_key}"},
                    json=_payload(
                        provider.model,
                        [{"role": "user", "content": "ping"}],
                        0,
                        8,
                        provider=provider,
                    ),
                    timeout=httpx.Timeout(budget, connect=min(2, budget)),
                )
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    raise ValueError("empty probe")
                _success(provider, (time.monotonic() - started) * 1000)
                return provider.name, _availability["latency_ms"]
            except Exception as exc:
                reason = _reason(exc)
                _failure(provider, exc)
    _unavailable(reason)
    return None, None
