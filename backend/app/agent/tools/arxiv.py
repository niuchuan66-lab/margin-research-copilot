"""arXiv search and download-into-library tools."""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.agent.tools.base import Tool, ToolContext, ToolResult
from app.models.schemas import Paper, PaperStatus
from app.services import ingestion
from app.services.discovery import search_arxiv
from app.store import paper_store

logger = logging.getLogger(__name__)

_MAX_PDF_BYTES = 40 * 1024 * 1024
_PARSE_WAIT_SECONDS = 15.0

_ARXIV_ID_RE = re.compile(r"(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)", re.I)


class ArxivSearchArgs(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    limit: int = Field(default=5, ge=1, le=20)


class ArxivDownloadArgs(BaseModel):
    arxiv_id: str | None = None
    title: str | None = None


class ArxivSearchTool(Tool):
    name = "arxiv.search"
    description = "在 arXiv 上按主题检索论文，返回标题、作者、年份与链接。"
    args_model = ArxivSearchArgs

    async def run(self, args: BaseModel, context: ToolContext) -> ToolResult:
        search_args: ArxivSearchArgs = args  # type: ignore[assignment]
        try:
            hits = await search_arxiv(search_args.query, search_args.limit)
        except Exception as exc:
            logger.warning("arxiv.search failed: %s", exc)
            return ToolResult(ok=False, summary=f"arXiv 检索失败：{exc}")
        if not hits:
            return ToolResult(ok=True, summary="arXiv 没有返回结果。", data={"hits": []})
        titles = "、".join(hit.title[:80] for hit in hits[:3])
        return ToolResult(
            ok=True,
            summary=f"找到 {len(hits)} 篇：{titles}",
            data={"hits": [hit.model_dump() for hit in hits]},
        )


class ArxivDownloadTool(Tool):
    name = "arxiv.download"
    description = (
        "按 arXiv ID 或标题下载论文 PDF 并入库解析；只允许 https://arxiv.org/pdf/<id> 这一种来源。"
    )
    args_model = ArxivDownloadArgs

    async def run(self, args: BaseModel, context: ToolContext) -> ToolResult:
        download_args: ArxivDownloadArgs = args  # type: ignore[assignment]
        arxiv_id, hit = await _resolve_target(download_args, context.question)
        if arxiv_id is None:
            return ToolResult(
                ok=False,
                summary=f"没有找到可下载的 arXiv 论文：{download_args.title or ''}",
            )

        existing = _existing_paper(arxiv_id)
        if existing is not None:
            state = "已解析可检索" if existing.status == PaperStatus.ready else "已入库"
            return ToolResult(
                ok=True,
                summary=f"arXiv {arxiv_id} 已在库中（{state}）",
                data={"paper_id": existing.id, "exists": True},
            )

        title = hit.title if hit is not None and hit.title else f"{arxiv_id}.pdf"
        try:
            paper = await _download_pdf(arxiv_id, title)
            ingestion.schedule_parse(paper.id)
            job = await ingestion.wait_for_parse(paper.id, _PARSE_WAIT_SECONDS)
        except (ingestion.IngestionError, _DownloadError) as exc:
            return ToolResult(ok=False, summary=str(exc))
        paper_id = paper.id
        if job is not None and job.status == "failed":
            return ToolResult(
                ok=False,
                summary=f"论文已保存，但解析失败：{job.error}",
                data={"paper_id": paper_id},
            )
        state = (
            "解析完成，可检索"
            if job and job.status == "done"
            else "已下载，正在排队或解析，稍后可到书架查看"
        )

        return ToolResult(
            ok=True,
            summary=f"arXiv {arxiv_id} 已下载入库：{state}",
            data={"paper_id": paper_id, "arxiv_id": arxiv_id, "title": title},
            artifacts=[{"kind": "library", "label": "去书架查看", "paper_id": paper_id}],
        )


class _DownloadError(Exception):
    pass


async def _resolve_target(args: ArxivDownloadArgs, question: str) -> tuple[str | None, Any]:
    if args.arxiv_id:
        cleaned = _clean_id(args.arxiv_id)
        if cleaned is None:
            return None, None
        try:
            hits = await search_arxiv(cleaned, 1)
            hit = hits[0] if hits else None
        except Exception:
            hit = None
        return cleaned, hit
    if args.title:
        try:
            hits = await search_arxiv(args.title, 3, title_only=True)
        except Exception as exc:
            logger.warning("arxiv title search failed: %s", exc)
            return None, None
        for hit in hits:
            if hit.arxiv_id:
                return hit.arxiv_id, hit
        return None, None
    match = _ARXIV_ID_RE.search(question)
    if match:
        cleaned = _clean_id(match.group(1))
        return cleaned, None
    return None, None


def _clean_id(value: str) -> str | None:
    text = value.strip()
    text = re.sub(r"^https?://arxiv\.org/(?:abs|pdf)/", "", text, flags=re.I)
    text = re.sub(r"\.pdf$", "", text, flags=re.I)
    return text if _ARXIV_ID_RE.fullmatch(text) else None


def _existing_paper(arxiv_id: str) -> Paper | None:
    return next(
        (
            paper
            for paper in paper_store.list()
            if str(paper.metadata.get("arxiv_id", "")).strip() == arxiv_id
        ),
        None,
    )


async def _download_pdf(arxiv_id: str, title: str) -> Paper:
    url = f"https://arxiv.org/pdf/{arxiv_id}"
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            for _ in range(5):
                async with client.stream("GET", url) as response:
                    if response.is_redirect:
                        target = response.url.join(response.headers["location"])
                        if target.scheme != "https" or target.host not in {
                            "arxiv.org",
                            "export.arxiv.org",
                            "www.arxiv.org",
                        }:
                            raise _DownloadError("论文下载跳转到未授权来源")
                        url = str(target)
                        continue
                    if response.status_code != 200:
                        raise _DownloadError(f"arXiv 下载失败：HTTP {response.status_code}")
                    if "text/html" in response.headers.get("content-type", ""):
                        raise _DownloadError("arXiv 返回了网页而非 PDF，请核对论文 ID")
                    return await ingestion.ingest_pdf(
                        f"{arxiv_id.replace('/', '_')}.pdf",
                        response.aiter_bytes(65536),
                        title=title,
                        max_bytes=_MAX_PDF_BYTES,
                        metadata={"arxiv_id": arxiv_id, "source": "arxiv"},
                    )
        raise _DownloadError("论文下载重定向次数过多")
    except (ingestion.IngestionError, _DownloadError):
        raise
    except Exception as exc:
        logger.warning("arXiv download failed (%s)", type(exc).__name__)
        raise _DownloadError("arXiv 下载失败，请稍后重试") from exc
