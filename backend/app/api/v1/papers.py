from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.models.schemas import (
    Block,
    DedupActionRequest,
    DedupActionResponse,
    DedupCandidate,
    Paper,
    PaperStatus,
    PaperSummary,
    ParseJobResponse,
    UploadResponse,
    VersionDiffResponse,
)
from app.services import ingestion
from app.services.dedup import jaccard, shingles, version_number
from app.services.indexing import remove_paper_from_index
from app.services.ingestion import _dedup
from app.services.jobs import ParseJob, jobs
from app.services.version_diff import diff_papers
from app.store import paper_store

router = APIRouter(prefix="/papers", tags=["papers"])

_PDF_MIME_TYPES = {"application/pdf", "application/octet-stream"}


def _summary(paper: Paper) -> PaperSummary:
    return PaperSummary.model_validate(paper.model_dump())


def _job_response(job: ParseJob) -> ParseJobResponse:
    return ParseJobResponse(
        job_id=job.id,
        paper_id=job.paper_id,
        status=job.status,
        stage=job.stage,
        current=job.current,
        total=job.total,
        percent=job.percent,
        message=job.message,
        error=job.error,
        dedup=job.dedup,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


@router.get("", response_model=list[PaperSummary])
def list_papers() -> list[PaperSummary]:
    return paper_store.summaries()


@router.post("", response_model=UploadResponse, status_code=201)
async def upload_paper(file: UploadFile = File(...)) -> UploadResponse:  # noqa: B008
    filename = file.filename or "untitled.pdf"
    if Path(filename).suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="只接受 PDF 文件")
    content_type = (file.content_type or "").lower()
    if content_type and content_type not in _PDF_MIME_TYPES:
        raise HTTPException(status_code=400, detail="只接受 PDF 文件")

    async def chunks():
        while chunk := await file.read(65536):
            yield chunk

    try:
        paper = await ingestion.ingest_pdf(filename, chunks())
        return UploadResponse(paper=_summary(paper))
    finally:
        await file.close()


@router.get("/{paper_id}", response_model=Paper)
def get_paper(paper_id: str, include_blocks: bool = True) -> Paper:
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    if not include_blocks:
        return paper.model_copy(update={"blocks": []})
    return paper


@router.get("/{paper_id}/blocks", response_model=list[Block])
def get_page_blocks(
    paper_id: str,
    page: int = Query(default=1, ge=1),
) -> list[Block]:
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    return [block for block in paper.blocks if block.page == page]


@router.get("/{paper_id}/file")
def get_paper_file(paper_id: str) -> FileResponse:
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    path = Path(str(paper.metadata.get("file_path", "")))
    if not path.exists():
        raise HTTPException(status_code=404, detail="PDF 文件已丢失")
    return FileResponse(path, media_type="application/pdf", filename=paper.filename)


@router.post("/{paper_id}/parse", response_model=ParseJobResponse, status_code=202)
async def start_parse(paper_id: str) -> ParseJobResponse:
    return _job_response(ingestion.schedule_parse(paper_id))


@router.get("/{paper_id}/parse-status", response_model=ParseJobResponse)
def parse_status(paper_id: str) -> ParseJobResponse:
    job = jobs.latest_for_paper(paper_id)
    if job is None:
        raise HTTPException(status_code=404, detail="还没有解析任务")
    return _job_response(job)


@router.delete("/{paper_id}")
@router.post("/{paper_id}/delete")
def delete_paper(paper_id: str) -> dict[str, bool]:
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    return {"deleted": _delete_paper(paper_id)}


@router.get("/{paper_id}/versions", response_model=list[DedupCandidate])
def paper_versions(paper_id: str) -> list[DedupCandidate]:
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    if paper.status != PaperStatus.ready:
        return []
    text = "\n".join(block.text for block in paper.blocks[:200])
    new_shingles = shingles(text)
    results: list[DedupCandidate] = []
    for existing in paper_store.list():
        if existing.id == paper.id or existing.status != PaperStatus.ready:
            continue
        if not existing.blocks:
            continue
        old_text = "\n".join(block.text for block in existing.blocks[:200])
        similarity = jaccard(new_shingles, shingles(old_text))
        if similarity < 0.45:
            continue
        current_version = version_number(paper.filename)
        candidate_version = version_number(existing.filename)
        results.append(
            DedupCandidate(
                paper_id=existing.id,
                title=existing.title,
                similarity=round(similarity, 4),
                reason="同源版本",
                newer_version=(
                    current_version is not None
                    and candidate_version is not None
                    and candidate_version > current_version
                ),
            )
        )
    results.sort(key=lambda item: item.similarity, reverse=True)
    return results


@router.get("/{paper_id}/diff/{old_id}", response_model=VersionDiffResponse)
async def paper_diff(paper_id: str, old_id: str) -> VersionDiffResponse:
    new_paper = paper_store.get(paper_id)
    old_paper = paper_store.get(old_id)
    if new_paper is None or old_paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    if paper_id == old_id:
        raise HTTPException(status_code=400, detail="不能与自身对比")
    return await diff_papers(new_paper, old_paper)


@router.post("/{paper_id}/dedup", response_model=DedupActionResponse)
def resolve_dedup(paper_id: str, payload: DedupActionRequest) -> DedupActionResponse:
    paper = paper_store.get(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    result = _dedup(paper)
    if result is None or not result.candidates:
        raise HTTPException(status_code=400, detail="没有可处理的重复候选")

    candidate = result.candidates[0]
    if payload.candidate_id:
        candidate = next(
            (item for item in result.candidates if item.paper_id == payload.candidate_id),
            None,
        )
        if candidate is None:
            raise HTTPException(status_code=404, detail="重复候选不存在")
    if candidate.paper_id == paper_id:
        raise HTTPException(status_code=400, detail="不能与自身去重")

    if payload.action == "replace":
        if not _delete_paper(candidate.paper_id):
            raise HTTPException(status_code=404, detail="旧版论文不存在")
        return DedupActionResponse(
            action="replace",
            kept=paper_id,
            removed=candidate.paper_id,
        )
    return DedupActionResponse(action="keep", kept=paper_id)


def _delete_paper(paper_id: str) -> bool:
    ingestion.ensure_not_parsing(paper_id)
    paper = paper_store.get(paper_id)
    if paper is None:
        return False
    path = Path(str(paper.metadata.get("file_path", "")))
    if path.exists():
        path.unlink()
    remove_paper_from_index(paper_id)
    return paper_store.delete(paper_id)
