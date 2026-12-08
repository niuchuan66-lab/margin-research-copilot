"""One ingestion and bounded parse pipeline for uploads and downloaded papers."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterable
from pathlib import Path
from threading import Event

from app.core.config import settings
from app.models.schemas import Block, DedupResult, Paper, PaperStatus
from app.services.dedup import compare
from app.services.indexing import index_paper, remove_paper_from_index
from app.services.jobs import ParseJob, jobs
from app.services.parsing import _PDFIUM_LOCK, parse_pdf
from app.store import paper_store

logger = logging.getLogger(__name__)
_parse_tasks: dict[str, asyncio.Task[None]] = {}
_parse_semaphore = asyncio.Semaphore(max(1, settings.parse_concurrency))


class IngestionError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _check_page_limit(path: Path) -> None:
    try:
        try:
            from pypdf import PdfReader
        except ImportError:
            import pypdfium2 as pdfium

            with _PDFIUM_LOCK:
                document = pdfium.PdfDocument(str(path))
                try:
                    pages = len(document)
                finally:
                    document.close()
        else:
            # Avoid competing with native parsing, and close large input files
            # before the accepted upload is moved to its permanent location.
            with path.open("rb") as source:
                pages = len(PdfReader(source).pages)
        if pages < 1:
            raise IngestionError("PDF 没有可读取的页面")
        if pages > settings.max_pdf_pages:
            raise IngestionError(f"PDF 页数 {pages} 超过上限 {settings.max_pdf_pages}", 413)
    except IngestionError:
        raise
    except ImportError as exc:
        raise IngestionError("PDF 校验服务暂不可用", 503) from exc
    except Exception as exc:
        raise IngestionError("PDF 已损坏、加密或无法读取") from exc


async def ingest_pdf(
    filename: str,
    chunks: AsyncIterable[bytes],
    *,
    title: str | None = None,
    metadata: dict | None = None,
    max_bytes: int | None = None,
) -> Paper:
    if Path(filename).suffix.lower() != ".pdf":
        raise IngestionError("只接受 PDF 文件")
    if not paper_store.persistent:
        raise IngestionError("文献存储暂不可用，请稍后重试", 503)
    settings.ensure_dirs()
    paper_id = uuid.uuid4().hex[:12]
    path = settings.upload_dir / f"{paper_id}.pdf"
    partial = path.with_suffix(".part")
    limit = settings.max_upload_mb * 1024 * 1024
    if max_bytes is not None:
        limit = min(limit, max_bytes)
    size = 0
    header = bytearray()
    try:
        with partial.open("wb") as target:
            async for chunk in chunks:
                size += len(chunk)
                if size > limit:
                    raise IngestionError(f"文件超过 {limit / 1024 / 1024:g} MB", 413)
                if len(header) < 1029:
                    header.extend(chunk[: 1029 - len(header)])
                target.write(chunk)
        offset = header.find(b"%PDF-")
        if offset < 0 or offset > 1024:
            raise IngestionError("文件不是有效的 PDF（缺少 %PDF 文件头）")
        await asyncio.to_thread(_check_page_limit, partial)
        partial.replace(path)
        paper = Paper(
            id=paper_id,
            filename=Path(filename).name,
            title=title or Path(filename).stem,
            metadata={**(metadata or {}), "file_path": str(path), "size_bytes": size},
        )
        paper_store.add(paper)
        return paper
    except BaseException:
        partial.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        raise


def schedule_parse(paper_id: str, *, recovering: ParseJob | None = None) -> ParseJob:
    if not jobs.persistent or not paper_store.persistent:
        raise IngestionError("文献存储暂不可用，请稍后重试", 503)
    paper = paper_store.get(paper_id)
    if paper is None:
        raise IngestionError("论文不存在", 404)
    path = Path(str(paper.metadata.get("file_path", "")))
    if not path.is_file():
        raise IngestionError("PDF 文件已丢失", 404)
    current = jobs.latest_for_paper(paper_id)
    if paper_id in _parse_tasks and current is not None:
        return current
    if recovering is None and len(_parse_tasks) >= max(1, settings.parse_queue_limit):
        raise IngestionError("解析队列已满，请稍后重试", 429)
    job = recovering or jobs.create(paper_id)
    jobs.update(
        job.id,
        status="queued",
        stage="queued",
        error=None,
        finished_at=None,
        current=0,
        percent=0.0,
        message="排队等待解析",
    )
    paper_store.update(paper_id, status=PaperStatus.parsing)
    task = asyncio.create_task(_run_parse(job.id, paper_id, path))
    _parse_tasks[paper_id] = task

    def finished(done: asyncio.Task) -> None:
        if _parse_tasks.get(paper_id) is done:
            _parse_tasks.pop(paper_id, None)

    task.add_done_callback(finished)
    return job


async def wait_for_parse(paper_id: str, timeout: float = 15) -> ParseJob | None:
    task = _parse_tasks.get(paper_id)
    if task is not None:
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except TimeoutError:
            pass
    return jobs.latest_for_paper(paper_id)


def resume_pending() -> None:
    for job in jobs.pending():
        try:
            schedule_parse(job.paper_id, recovering=job)
        except IngestionError as exc:
            jobs.update(job.id, status="failed", stage="failed", error=str(exc), message=str(exc))
            paper_store.update(job.paper_id, status=PaperStatus.failed)


async def shutdown_parses() -> None:
    tasks = list(_parse_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _parse_tasks.clear()


async def _run_parse(job_id: str, paper_id: str, path: Path) -> None:
    try:
        async with _parse_semaphore:
            paper = paper_store.get(paper_id)
            if paper is None:
                raise IngestionError("论文不存在", 404)
            jobs.update(job_id, status="running", stage="extract", message="开始解析")
            await _parse_paper(job_id, paper_id, path, paper)
    except asyncio.CancelledError:
        jobs.update(job_id, status="queued", stage="queued", message="服务重启后继续解析")
        raise
    except Exception as exc:
        logger.exception("Parse job %s failed", job_id)
        paper_store.update(paper_id, status=PaperStatus.failed)
        jobs.update(job_id, status="failed", stage="failed", error=str(exc), message=str(exc))


async def _parse_paper(job_id: str, paper_id: str, path: Path, paper: Paper) -> None:
    cancelled = Event()

    def progress(stage: str, current: int, total: int, message: str) -> None:
        if not cancelled.is_set():
            jobs.update(
                job_id, status="running", stage=stage, current=current, total=total, message=message
            )

    try:
        parsed = await asyncio.to_thread(parse_pdf, path, progress)
        from app.services.document_enrichment import enrich_document

        parsed = await enrich_document(path, parsed, progress)
        from app.services.document_structure import recover_metadata

        recover_metadata(parsed, paper.filename)
        parsed.metadata["parser_version"] = "0.4"
        meta_title = " ".join(str(parsed.metadata.get("title") or "").split())
        title = (
            meta_title if _looks_like_title(meta_title) else _derive_title(parsed.blocks)
        ) or paper.title
        skipped = int(parsed.metadata.get("ocr_skipped_pages", 0))
        warnings = [f"有 {skipped} 页未完成 OCR，检索和问答仅涵盖已解析内容。"] if skipped else []
        candidate = paper.model_copy(
            update={
                "title": title,
                "pages": parsed.pages,
                "blocks": parsed.blocks,
                "references": parsed.references,
                "parse_engine": parsed.parse_engine,
                "metadata": {
                    **paper.metadata,
                    **parsed.metadata,
                    "file_path": str(path),
                    "parse_warnings": warnings,
                    "parse_complete": not skipped,
                },
            }
        )
        jobs.update(job_id, stage="index", message="建立检索索引")
        await asyncio.to_thread(index_paper, candidate)
        if paper_store.get(paper_id) is None:
            remove_paper_from_index(paper_id)
            raise IngestionError("论文不存在", 404)
        updated = paper_store.update(
            paper_id,
            status=PaperStatus.ready,
            title=candidate.title,
            pages=candidate.pages,
            blocks=candidate.blocks,
            references=candidate.references,
            parse_engine=candidate.parse_engine,
            metadata=candidate.metadata,
        )
        if updated is None:
            raise IngestionError("论文不存在", 404)
        dedup = await asyncio.to_thread(_dedup, updated)
        jobs.update(
            job_id,
            status="done",
            stage="done",
            current=parsed.pages,
            total=parsed.pages,
            percent=100.0,
            message=(
                f"解析完成：{len(parsed.blocks)} 个文本块" + ("；存在未解析页面" if skipped else "")
            ),
            dedup=dedup.model_dump() if dedup else None,
        )
    except asyncio.CancelledError:
        cancelled.set()
        raise
    except Exception as exc:
        remove_paper_from_index(paper_id)
        paper_store.update(
            paper_id,
            status=PaperStatus.failed,
            metadata={**paper.metadata, "parse_error": str(exc)},
        )
        jobs.update(
            job_id, status="failed", stage="failed", error=str(exc), message=f"解析失败：{exc}"
        )


def ensure_not_parsing(paper_id: str) -> None:
    if paper_id in _parse_tasks:
        raise IngestionError("论文正在解析，请完成后再删除或替换", 409)


def _derive_title(blocks: list[Block]) -> str | None:
    lines = [
        " ".join(line.split())
        for block in blocks[:6]
        for line in block.text.splitlines()
        if line.strip()
    ]
    for index, candidate in enumerate(lines):
        if not _looks_like_title(candidate):
            continue
        if index + 1 < len(lines):
            following = lines[index + 1]
            if candidate.endswith(":") and _looks_like_title_fragment(following):
                return f"{candidate} {following}"[:220]
            if (
                candidate.isupper()
                and following.isupper()
                and _looks_like_title_fragment(following)
            ):
                return f"{candidate} {following}"[:220]
            if (
                following[:1].islower()
                and len(following.split()) <= 6
                and not candidate.endswith((".", "?", "!"))
            ):
                return f"{candidate} {following}"[:220]
        return candidate
    return None


def _looks_like_title_fragment(line: str) -> bool:
    return 3 <= len(line) <= 120 and not line.endswith((".", ",", ";"))


def _looks_like_title(line: str) -> bool:
    line = line.strip()
    if not 8 <= len(line) <= 220:
        return False
    lowered = line.lower()
    if lowered.endswith((".qxd", ".indd", ".doc", ".docx", ".pdf")):
        return False
    if lowered.startswith(
        (
            "provided",
            "copyright",
            "license",
            "permission",
            "arxiv",
            "this work",
            "abstract",
            "journal of",
            "published in",
            "published as",
            "proceedings",
            "association for computational linguistics",
            "submitted",
            "reviewed on openreview",
            "c 20",
        )
    ):
        return False
    if "@" in line or "http" in lowered:
        return False
    if line.count(",") >= 2 or "∗" in line or "†" in line:
        return False
    words = line.split()
    if not 2 <= len(words) <= 25:
        return False
    if line.endswith((".", "。", ",", "*", "†", "‡")):
        return False
    if not any(char.isalpha() for char in line):
        return False
    return any(char.isupper() for char in line)


def _dedup(paper: Paper) -> DedupResult | None:
    new_text = "\n".join(block.text for block in paper.blocks[:200])
    if not new_text.strip():
        return None
    candidates = [
        (
            existing.id,
            f"{existing.title or ''} {existing.filename}".strip(),
            "\n".join(block.text for block in existing.blocks[:200]),
        )
        for existing in paper_store.list()
        if existing.id != paper.id and existing.status == PaperStatus.ready and existing.blocks
    ]
    if not candidates:
        return None
    return compare(new_text, paper.filename, candidates)
