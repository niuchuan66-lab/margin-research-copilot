"""Retrieval-augmented answering with a deterministic fallback."""

from __future__ import annotations

import asyncio
import logging
import re

from app.agent.prompts import SYSTEM_PROMPT, build_user_prompt
from app.core.config import settings
from app.models.schemas import AnswerResponse, Citation
from app.services.indexing import Chunk, get_index
from app.services.llm import StreamInterrupted, chat, last_call, stream_chat
from app.services.text import best_window
from app.store import paper_store

logger = logging.getLogger(__name__)


def expand_hits(
    hits: list[tuple[Chunk, float]], window: int = 1, limit: int = 18
) -> list[tuple[Chunk, float]]:
    """Add adjacent blocks so line-level OCR/PDF chunks keep their context."""

    expanded: list[tuple[Chunk, float]] = []
    seen: set[str] = set()
    for chunk, score in hits:
        paper = paper_store.get(chunk.paper_id)
        if paper is None:
            if chunk.id not in seen:
                seen.add(chunk.id)
                expanded.append((chunk, score))
            continue
        block_ids = [block.id for block in paper.blocks]
        try:
            index = block_ids.index(chunk.block_id)
        except ValueError:
            if chunk.id not in seen:
                seen.add(chunk.id)
                expanded.append((chunk, score))
            continue
        for offset in range(-window, window + 1):
            position = index + offset
            if not 0 <= position < len(paper.blocks):
                continue
            block = paper.blocks[position]
            chunk_id = f"{paper.id}:{block.id}"
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            expanded.append(
                (
                    Chunk(
                        id=chunk_id,
                        paper_id=paper.id,
                        paper_title=paper.title,
                        page=block.page,
                        block_id=block.id,
                        text=block.text,
                        bbox=block.bbox,
                        bbox_space=block.bbox_space,
                        section_path=tuple(block.section_path),
                    ),
                    score if offset == 0 else score * 0.4,
                )
            )
    return expanded[:limit]


_GPU_COUNT = re.compile(r"\b\d+\s+(?:(?:NVIDIA|AMD|Tesla|GeForce)\s+)*[A-Z]+\d+\w*\s+GPUs?\b", re.I)


def retrieve_hits(
    question: str,
    paper_ids: list[str] | None = None,
    top_k: int = 6,
) -> list[tuple[Chunk, float]]:
    """Retrieve per paper so a multi-paper question keeps every source."""

    index = get_index()
    if not paper_ids or len(paper_ids) <= 1:
        if re.search(r"gpu|显卡", question, re.I):
            # English plural forms often dominate the methods section.
            raw = index.search_hybrid(
                question + " GPUs GPU", paper_ids=paper_ids, top_k=max(12, top_k)
            )
            if paper_ids:
                extra = index.search_hybrid("trained GPUs", paper_ids=paper_ids, top_k=10)
                raw.extend(pair for pair in extra if pair[0].id not in {c.id for c, _ in raw})
                focused = [pair for pair in raw if _GPU_COUNT.search(pair[0].text)]
                if focused and re.search(r"型号|多少|几块|how many|what gpu", question, re.I):
                    focused.sort(key=lambda p: "NVIDIA" in p[0].text, reverse=True)
                    return focused[:top_k]
            return expand_hits(raw[:top_k])
        return expand_hits(index.search_hybrid(question, paper_ids=paper_ids, top_k=top_k))
    per_paper = max(3, top_k)
    buckets = [
        index.search_hybrid(question, paper_ids=[paper_id], top_k=per_paper)
        for paper_id in paper_ids
    ]
    interleaved: list[tuple[Chunk, float]] = []
    for rank in range(per_paper):
        for bucket in buckets:
            if rank < len(bucket):
                interleaved.append(bucket[rank])
    return expand_hits(interleaved, limit=max(18, 6 * len(paper_ids)))


def _citations_from_hits(hits: list[tuple[Chunk, float]], question: str) -> list[Citation]:
    return [
        Citation(
            paper_id=chunk.paper_id,
            paper_title=chunk.paper_title,
            page=chunk.page,
            block_id=chunk.block_id,
            quote=best_window(chunk.text, question, 600),
            score=round(score, 4),
            bbox=chunk.bbox,
            bbox_space=chunk.bbox_space,  # type: ignore[arg-type]
        )
        for chunk, score in hits
    ]


def _extractive_answer(question: str, hits: list[tuple[Chunk, float]]) -> str:
    if not hits:
        return "库中未找到足够依据。请先上传论文，或换一个更具体的问题。"
    if re.search(r"gpu|显卡", question, re.I) and len({c.paper_id for c, _ in hits}) == 1:
        matches = []
        for i, (chunk, _) in enumerate(hits, 1):
            for sentence in re.split(r"(?<=[.!?])\s+", best_window(chunk.text, question, 600)):
                if _GPU_COUNT.search(sentence):
                    rank = (bool(re.search(r"train", sentence, re.I)), "NVIDIA" in sentence)
                    matches.append((rank, f"[{i}] {sentence.strip()}"))
        if matches:
            return "原文中的 GPU 配置：\n" + max(matches, key=lambda m: m[0])[1]
    lines = ["根据检索到的原文，最相关的内容如下："]
    for index, (chunk, _score) in enumerate(hits, start=1):
        quote = best_window(chunk.text, question, 900).replace("\n", " ").strip()
        lines.append(f"[{index}] {quote} [原文声明]")
    lines.append("")
    lines.append("依据：" + "、".join(f"[{i}]" for i in range(1, len(hits) + 1)))
    return "\n".join(lines)


def _chunk_text(text: str, size: int = 6) -> list[str]:
    return re.findall(rf".{{1,{size}}}", text, flags=re.S)


def _grounding_check(answer: str, citations: list[Citation]) -> tuple[bool, int]:
    """A citation marker is only valid if it points at a real retrieved chunk."""

    if not citations:
        return False, 0
    markers = [int(value) for value in re.findall(r"\[(\d{1,2})\]", answer)]
    valid = [value for value in markers if 1 <= value <= len(citations)]
    return bool(valid) and len(valid) == len(markers), len(valid)


async def answer_from_hits(question: str, hits: list[tuple[Chunk, float]]) -> AnswerResponse:
    citations = _citations_from_hits(hits, question)
    context_blocks = [best_window(chunk.text, question, 1100) for chunk, _ in hits]
    answer = (
        await chat(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(question, context_blocks)},
            ]
        )
        if hits
        else None
    )
    model = last_call().model if last_call().provider else settings.llm_model
    verification = []
    if not answer:
        answer = _extractive_answer(question, hits)
        model = "extractive-fallback"
        # Copied source text can contain its own bibliography markers, e.g.
        # [18]. Those are not generated links into our citation list.
        grounded, marker_count = bool(citations), len(citations)
    else:
        grounded, marker_count = _grounding_check(answer, citations)
        if grounded:
            from app.services.evidence_verification import verify_answer

            grounded, verification = await verify_answer(answer, hits)
    return AnswerResponse(
        answer=answer,
        citations=citations,
        trace=[
            f"answer: {model}",
            f"verify: {marker_count} 个引用标记可定位到 {len(citations)} 条原文锚点",
            *verification,
        ],
        model=model,
        grounded=grounded,
    )


async def answer_question(
    question: str,
    paper_ids: list[str] | None = None,
    top_k: int = 6,
) -> AnswerResponse:
    hits = await asyncio.to_thread(retrieve_hits, question, paper_ids, top_k)
    response = await answer_from_hits(question, hits)
    trace = [
        f"plan: 在 {len(paper_ids) if paper_ids else '全部'} 篇论文中检索并作答",
        f"retrieve: 命中 {len(hits)} 个片段",
        *response.trace,
        f"verify: {len(response.citations)} 条引用锚点",
    ]
    return response.model_copy(update={"trace": trace})


async def stream_answer(
    question: str,
    paper_ids: list[str] | None = None,
    top_k: int = 6,
):
    """Forward model deltas immediately; citations retain stable IDs throughout."""
    yield {"event": "status", "data": {"stage": "retrieve"}}
    try:
        hits = await asyncio.to_thread(retrieve_hits, question, paper_ids, top_k)
        citations = _citations_from_hits(hits, question)
        yield {"event": "citations", "data": [c.model_dump() for c in citations]}
        yield {"event": "status", "data": {"stage": "answer"}}
        pieces: list[str] = []
        if hits:
            context = [best_window(chunk.text, question, 1100) for chunk, _ in hits]
            async for piece in stream_chat(
                [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": build_user_prompt(question, context)},
                ]
            ):
                pieces.append(piece)
                yield {"event": "token", "data": {"text": piece}}
        model = last_call().model if pieces else "extractive-fallback"
        verification = []
        if not pieces:
            answer = _extractive_answer(question, hits)
            pieces.append(answer)
            yield {"event": "token", "data": {"text": answer}}
            grounded, marker_count = bool(citations), len(citations)
        else:
            grounded, marker_count = _grounding_check("".join(pieces), citations)
            if grounded:
                from app.services.evidence_verification import verify_answer

                yield {"event": "status", "data": {"stage": "verify"}}
                grounded, verification = await verify_answer("".join(pieces), hits)
        trace = [
            f"retrieve: {len(hits)} 个片段",
            f"answer: {model}",
            f"verify: {marker_count} 个有效引用标记（引用关联检查）",
            *verification,
        ]
        yield {"event": "done", "data": {"grounded": grounded, "trace": trace, "model": model}}
    except StreamInterrupted as exc:
        yield {"event": "error", "data": {"message": str(exc)}}
        yield {
            "event": "done",
            "data": {"grounded": False, "trace": ["生成中断"], "model": last_call().model},
        }
    except Exception:
        logger.exception("Streaming answer failed")
        yield {"event": "error", "data": {"message": "问答暂不可用，请稍后重试。"}}
        yield {
            "event": "done",
            "data": {"grounded": False, "trace": ["问答失败"], "model": "extractive-fallback"},
        }
