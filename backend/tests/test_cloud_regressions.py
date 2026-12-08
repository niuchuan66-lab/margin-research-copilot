"""Failures observed during a real ModelScope library import."""

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest

from app.agent.graph import _verify
from app.core.config import LLMProvider
from app.models.schemas import Block, ParsedPaper
from app.services import ingestion, llm, parsing, qa
from app.services.indexing import Chunk


def test_distinct_documents_never_enter_pdfium_concurrently(monkeypatch):
    active = peak = 0
    counter_lock = Lock()
    start = Barrier(2)

    class Document:
        def __init__(self, path):
            nonlocal active, peak
            with counter_lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.03)

        def __len__(self):
            return 100

        def close(self):
            nonlocal active
            time.sleep(0.01)
            with counter_lock:
                active -= 1

    monkeypatch.setitem(sys.modules, "pypdfium2", SimpleNamespace(PdfDocument=Document))
    monkeypatch.setattr(parsing, "extract_references", lambda *a, **kw: [])
    monkeypatch.setattr(
        parsing,
        "_parse_hybrid",
        lambda *a: ParsedPaper(pages=100, blocks=[Block(id="b", page=1, text="evidence")]),
    )

    def run(path):
        start.wait()
        return parsing.parse_pdf(path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ["first.pdf", "second.pdf"]))
    assert len(results) == 2
    assert peak == 1
    assert active == 0


def test_page_validation_avoids_native_parser(monkeypatch, tmp_path):
    def unsafe(*a):
        raise AssertionError("validation must not enter PDFium")

    monkeypatch.setitem(sys.modules, "pypdfium2", SimpleNamespace(PdfDocument=unsafe))
    monkeypatch.setitem(
        sys.modules, "pypdf", SimpleNamespace(PdfReader=lambda file: SimpleNamespace(pages=[1, 2]))
    )
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"%PDF-1.4")
    ingestion._check_page_limit(path)
    path.rename(tmp_path / "accepted.pdf")


@pytest.mark.parametrize(
    "name,model,thinking,expected",
    [
        ("modelscope", "Qwen/Qwen3.5-35B-A3B", False, False),
        ("modelscope", "Qwen/Qwen3.5-35B-A3B", True, True),
        ("openai", "gpt-test", False, None),
        ("deepseek", "deepseek-chat", False, None),
        ("modelscope", "another/model", False, None),
    ],
)
def test_thinking_controls_are_provider_and_model_specific(
    monkeypatch, name, model, thinking, expected
):
    monkeypatch.setattr(llm, "settings", SimpleNamespace(llm_enable_thinking=thinking))
    provider = LLMProvider(name, "https://test/v1", "fake", model)
    payload = llm._payload(model, [], 0.1, 64, provider=provider)
    if expected is None:
        assert "enable_thinking" not in payload
        assert "chat_template_kwargs" not in payload
    else:
        assert payload["enable_thinking"] is expected
        assert payload["chat_template_kwargs"] == {"enable_thinking": expected}


@pytest.mark.asyncio
async def test_extractive_source_bibliography_is_not_a_generated_citation(monkeypatch):
    chunk = Chunk(
        id="p:b",
        paper_id="p",
        paper_title="Paper",
        page=1,
        block_id="b",
        text="Prior work [18] introduces attention.",
        bbox=None,
    )

    async def unavailable(*a, **kw):
        return None

    async def empty_stream(*a, **kw):
        if False:
            yield ""

    monkeypatch.setattr(qa, "chat", unavailable)
    monkeypatch.setattr(qa, "stream_chat", empty_stream)
    monkeypatch.setattr(qa, "retrieve_hits", lambda *a: [(chunk, 1)])
    response = await qa.answer_from_hits("attention", [(chunk, 1)])
    assert response.grounded
    assert "[18]" in response.answer
    state = {
        "hits": [(chunk, 1)],
        "answer": response.answer,
        "model": response.model,
        "citations": [c.model_dump() for c in response.citations],
    }
    assert (await _verify(state))["grounded"]
    events = [e async for e in qa.stream_answer("attention")]
    assert events[-1]["data"]["grounded"]
    assert not qa._grounding_check("Invented link [99]", response.citations)[0]
    state["citations"][0]["block_id"] = "wrong-source"
    assert not (await _verify(state))["grounded"]
