"""Render the bundled program only. Never evaluate downloaded or model-generated scripts."""

from pathlib import Path

from app.services.chart_program import draw


def render_chart(chart, title, kind, format="png"):
    font = Path(__file__).resolve().parents[1] / "assets/MarginResearchSans.ttf"
    return draw(chart.columns, chart.rows, title, kind, format, font)
