from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.models.schemas import (
    ChartRequest,
    ChartResponse,
    FigureRequest,
    FigureResponse,
    OutlineRequest,
    OutlineResponse,
)
from app.services.writing import (
    build_outline_llm,
    csv_to_chart_llm,
    render_figure_llm,
)
from app.store import paper_store

router = APIRouter(prefix="/writing", tags=["writing"])


@router.post("/outline", response_model=OutlineResponse)
async def outline(payload: OutlineRequest) -> OutlineResponse:
    if payload.paper_ids:
        papers = [paper_store.get(paper_id) for paper_id in payload.paper_ids]
        papers = [paper for paper in papers if paper is not None]
    else:
        papers = [paper for paper in paper_store.list() if paper.status.value == "ready"][:8]
    return await build_outline_llm(payload.idea, papers, payload.language)


@router.post("/figure", response_model=FigureResponse)
async def figure(payload: FigureRequest) -> FigureResponse:
    try:
        return await render_figure_llm(payload.kind, payload.spec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/chart/export")
def chart_export(payload: ChartRequest, format: str = "png"):
    from fastapi.responses import Response

    from app.services.plotting import render_chart
    from app.services.writing import csv_to_chart

    if format not in {"png", "svg", "pdf"}:
        raise HTTPException(400, "不支持的导出格式")
    try:
        result = csv_to_chart(
            payload.csv,
            payload.title,
            "line" if payload.chart_type == "radar3d" else payload.chart_type,
        )
        raw = render_chart(result, payload.title, payload.chart_type, format)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(
        raw,
        media_type={"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}[format],
        headers={"Content-Disposition": f'attachment; filename="figure.{format}"'},
    )


@router.post("/chart", response_model=ChartResponse)
async def chart(payload: ChartRequest) -> ChartResponse:
    try:
        return await csv_to_chart_llm(payload.csv, payload.title, payload.chart_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
