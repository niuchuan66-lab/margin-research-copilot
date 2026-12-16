from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.models.schemas import (
    BlockKind,
    Paper,
    TextTranslationRequest,
    TextTranslationResponse,
    TranslatedBlock,
    TranslationRequest,
)
from app.services import translation_jobs
from app.services.translation import translate_text
from app.store import paper_store

router = APIRouter(prefix="/reader", tags=["reader"])
_structure_locks = {}


def _paper(paper_id: str) -> Paper:
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    return paper


def _heading_level(title: str, path: list[str]) -> int:
    if path:
        return max(len(path), 1)
    match = re.match(r"^(\d+(?:\.\d+)*)\.?\s", title.strip())
    if match:
        return match.group(1).count(".") + 1
    return 1


_REF_INDEX = re.compile(r"^\[(\d{1,3})\]")


@router.get("/{paper_id}/references")
def references(paper_id: str) -> list[dict]:
    paper = _paper(paper_id)
    anchored = [r for r in paper.references if r.block_id and r.page]
    if anchored:
        return [
            {
                "index": r.index,
                "label": r.label,
                "reference_id": r.id,
                "page": r.page,
                "block_id": r.block_id,
                "bbox": r.bbox,
                "text": r.raw or r.title or "",
            }
            for r in anchored
        ]
    items: list[dict] = []
    for block in paper.blocks:
        if block.kind != BlockKind.reference:
            continue
        match = _REF_INDEX.match(block.text.strip())
        items.append(
            {
                "index": int(match.group(1)) if match else None,
                "page": block.page,
                "block_id": block.id,
                "bbox": block.bbox,
                "text": block.text[:600],
            }
        )
    if items:
        return items
    return [
        {
            "index": index,
            "page": None,
            "block_id": reference.id,
            "bbox": None,
            "text": reference.raw or reference.title or "",
        }
        for index, reference in enumerate(paper.references, start=1)
    ]


@router.get("/{paper_id}/anchors")
def anchors(paper_id: str, page: int | None = None) -> list[dict]:
    paper = _paper(paper_id)
    blocks = (
        paper.blocks if page is None else [block for block in paper.blocks if block.page == page]
    )
    return [
        {
            "block_id": block.id,
            "page": block.page,
            "bbox": block.bbox,
            "bbox_space": block.bbox_space,
            "kind": block.kind,
            "section_path": block.section_path,
            "text": block.text[:400],
        }
        for block in blocks
    ]


@router.get("/{paper_id}/outline")
def outline(paper_id: str) -> list[dict]:
    paper = _paper(paper_id)
    headings = [block for block in paper.blocks if block.kind == BlockKind.heading]
    if headings:
        return [
            {
                "block_id": block.id,
                "title": block.text[:240],
                "page": block.page,
                "level": _heading_level(block.text, block.section_path),
            }
            for block in headings
        ]
    return [
        {
            "block_id": block.id,
            "title": block.text[:80],
            "page": block.page,
            "level": 1,
        }
        for block in paper.blocks[:12]
        if len(block.text.strip()) >= 20
    ]


@router.post("/translate", response_model=list[TranslatedBlock])
async def translate(payload: TranslationRequest) -> list[TranslatedBlock]:
    paper = _paper(payload.paper_id)
    selected = [
        block
        for block in paper.blocks
        if not payload.block_ids or block.id in set(payload.block_ids)
    ]
    if not selected:
        raise HTTPException(status_code=400, detail="没有可翻译的文本块")
    return await translation_jobs.translate_selected(paper, selected, payload.target_lang)


class WholeTranslationRequest(BaseModel):
    target_lang: Literal["zh-CN", "en"] = "zh-CN"


@router.post("/{paper_id}/translation-jobs")
async def translate_whole(paper_id: str, payload: WholeTranslationRequest) -> dict:
    paper = _paper(paper_id)
    if not paper.blocks:
        raise HTTPException(400, "请先解析论文")
    try:
        return translation_jobs.start(paper, payload.target_lang)
    except ValueError as exc:
        raise HTTPException(429, str(exc)) from exc


def _translation_job(job_id: str) -> dict:
    job = translation_jobs.store().get(job_id)
    if job is None:
        raise HTTPException(404, "翻译任务不存在")
    return job


@router.get("/translation-jobs/{job_id}")
def translation_status(job_id: str, page: int | None = None) -> dict:
    job = _translation_job(job_id)
    paper = _paper(job["paper_id"])
    return {
        **job,
        "blocks": translation_jobs.cached_page(paper, job["language"], page) if page else [],
    }


@router.post("/translation-jobs/{job_id}/cancel")
def translation_cancel(job_id: str) -> dict:
    _translation_job(job_id)
    return translation_jobs.cancel(job_id)


@router.get("/translation-jobs/{job_id}/export")
def translation_export(job_id: str, format: Literal["markdown", "html"] = "markdown") -> Response:
    job = _translation_job(job_id)
    try:
        text = translation_jobs.export(job, _paper(job["paper_id"]), format)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    extension = "md" if format == "markdown" else "html"
    filename = f"translation-{job['paper_id']}.{extension}"
    return Response(
        text,
        media_type="text/markdown" if format == "markdown" else "text/html",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{paper_id}/translations")
def translated_page(paper_id: str, page: int, target_lang: str = "zh-CN") -> list[TranslatedBlock]:
    return translation_jobs.cached_page(_paper(paper_id), target_lang, page)


@router.post("/{paper_id}/references/rebuild")
def rebuild_references(paper_id: str) -> dict:
    from app.models.schemas import ParsedPaper
    from app.services.document_structure import recover_metadata, recover_references
    from app.services.indexing import index_paper
    from app.services.ingestion import ensure_not_parsing

    ensure_not_parsing(paper_id)
    paper = _paper(paper_id).model_copy(deep=True)
    parsed = ParsedPaper(
        pages=paper.pages, blocks=paper.blocks, references=paper.references, metadata=paper.metadata
    )
    from app.services.document_enrichment import prune_unsupported_references

    prune_unsupported_references(parsed)
    recover_references(parsed)
    from app.services.reference_repair import repair_scanned_references

    repair_scanned_references(Path(paper.metadata.get("file_path", "")), parsed)
    recover_metadata(parsed, paper.filename)
    parsed.metadata["references_version"] = "0.5"
    ensure_not_parsing(paper_id)
    if _paper(paper_id).updated_at != paper.updated_at:
        raise HTTPException(409, "论文已更新，请重新核查条目")
    updated = paper_store.update(
        paper_id, blocks=parsed.blocks, references=parsed.references, metadata=parsed.metadata
    )
    index_paper(updated)
    return {
        "count": len(parsed.references),
        "method": parsed.metadata.get("reference_extraction"),
        "gaps": parsed.metadata.get("reference_gaps", []),
        "repairs": parsed.metadata.get("reference_repairs", []),
    }


@router.post("/{paper_id}/structure")
async def enrich_page(paper_id: str, page: int) -> dict:
    import asyncio

    _paper(paper_id)
    lock = _structure_locks.setdefault(paper_id, asyncio.Lock())
    async with lock:
        return await _enrich_page(paper_id, page)


async def _enrich_page(paper_id: str, page: int) -> dict:
    from app.models.schemas import ParsedPaper
    from app.services.document_enrichment import enrich_document
    from app.services.indexing import index_paper
    from app.services.ingestion import ensure_not_parsing

    ensure_not_parsing(paper_id)
    paper = _paper(paper_id).model_copy(deep=True)
    if not 1 <= page <= paper.pages:
        raise HTTPException(400, "页码超出范围")
    parsed = ParsedPaper(
        pages=paper.pages, blocks=paper.blocks, references=paper.references, metadata=paper.metadata
    )
    parsed = await enrich_document(Path(paper.metadata["file_path"]), parsed, pages=[page])
    if page in parsed.metadata.get("structure_last_attempt", {}).get("failed_pages", []):
        raise HTTPException(503, "本页识别暂不可用，请稍后重试")
    if page not in parsed.metadata.get("structure_enrichment", {}).get("pages", []):
        raise HTTPException(503, "本页识别暂不可用，请稍后重试")
    ensure_not_parsing(paper_id)
    if _paper(paper_id).updated_at != paper.updated_at:
        raise HTTPException(409, "论文内容已变化，请重新识别本页")
    updated = paper_store.update(
        paper_id, blocks=parsed.blocks, references=parsed.references, metadata=parsed.metadata
    )
    index_paper(updated)
    return {
        "page": page,
        "blocks": [b for b in parsed.blocks if b.page == page],
        "metadata": parsed.metadata,
    }


@router.get("/{paper_id}/blocks/{block_id}/image")
def block_image(paper_id: str, block_id: str) -> Response:
    import io

    from PIL import Image

    from app.services.document_enrichment import page_image

    paper = _paper(paper_id)
    block = next((b for b in paper.blocks if b.id == block_id), None)
    if block is None or not block.bbox:
        raise HTTPException(404, "没有可显示的图像区域")
    raw, width, height = page_image(Path(paper.metadata["file_path"]), block.page)
    image = Image.open(io.BytesIO(raw))
    x0, y0, x1, y1 = block.bbox
    if block.bbox_space == "bottom-left":
        y0, y1 = height - y1, height - y0
    box = (
        max(0, round(x0 / width * image.width)),
        max(0, round(y0 / height * image.height)),
        min(image.width, round(x1 / width * image.width)),
        min(image.height, round(y1 / height * image.height)),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        raise HTTPException(404, "图像区域无效")
    output = io.BytesIO()
    image.crop(box).save(output, format="PNG")
    return Response(
        output.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/translate-text", response_model=TextTranslationResponse)
async def translate_selection(
    payload: TextTranslationRequest,
) -> TextTranslationResponse:
    translation, status = await translate_text(payload.text, payload.target_lang)
    return TextTranslationResponse(translation=translation, status=status)
