import ast

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import writing
from app.services.chart_sources import chart_sources
from app.services.writing import csv_to_chart


@pytest.mark.parametrize(
    "raw",
    [
        "label,y\nA,4ms",
        "x,y\nA,",
        "x,y\nA,inf",
        "x,y\nA,4,2",
        "x,x\n1,2",
        "x,y\nA,NaN",
        "x,y\nA,1e999",
        'x,y\n"missing,3',
        "x,y\n" + "A,2\n" * 201,
    ],
)
def test_reject_ambiguous_data(raw):
    with pytest.raises(ValueError):
        csv_to_chart(raw, "Example")


@pytest.mark.parametrize("kind", ["line", "bar"])
def test_exact_source_values_and_escaped_labels(kind):
    chart = csv_to_chart('\ufeffmodel,score_1\n"A, 1","1,234.5"\nB,-2.1e-2', "A & B", kind)
    scripts = chart_sources(chart, r"10% of A & B", kind)
    assert chart.option["series"][0]["data"] == [1234.5, -0.021]
    assert "(1,1234.5) (2,-0.021)" in scripts["tex"]
    assert r"10\% of A \& B" in scripts["tex"]
    assert r"score\_1" in scripts["tex"]
    assert f"{kind} [1234.5, -0.021]" in scripts["mmd"]
    ast.parse(scripts["py"])


@pytest.mark.parametrize("kind", ["radar", "radar3d"])
def test_radar_limits(kind):
    with pytest.raises(ValueError):
        csv_to_chart("m,a,b,c\n" + "A,2,1,3\n" * 21, "Chart", kind)
    with pytest.raises(ValueError):
        csv_to_chart("m,a,b,c\nA,2,-1,3", "Chart", kind)


def test_api_returns_matching_source_and_caption(monkeypatch):
    async def no_model(*args, **kwargs):
        return None

    monkeypatch.setattr(writing, "chat", no_model)
    result = TestClient(app).post("/api/v1/writing/chart", json={"csv": "x,y\nA,2\nB,6\nC,5"})
    assert result.status_code == 200
    chart = result.json()
    assert "2 至 6" in chart["caption"]
    assert "有波动" in chart["caption"]
    assert set(chart["scripts"]) == {"tex", "mmd", "py"}
