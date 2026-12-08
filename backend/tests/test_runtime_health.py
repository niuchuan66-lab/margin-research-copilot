from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

import app.api.v1.health as health
import app.main as main
from app.main import app


def test_normal_health_never_calls_generation_probe(monkeypatch):
    def unexpected():
        raise AssertionError("health polling must not call a paid API")

    monkeypatch.setattr(health, "probe_llm", unexpected)
    monkeypatch.setattr(health, "service_status", lambda: {"state": "unavailable"})
    payload = TestClient(app).get("/api/v1/health").json()
    assert payload["status"] == "degraded"
    assert payload["capabilities"]["llm"] is False
    assert payload["llm_status"] == "unavailable"


def test_liveness_is_separate_from_model_readiness(monkeypatch):
    monkeypatch.setattr(health, "service_status", lambda: {"state": "unknown"})
    client = TestClient(app)
    assert client.get("/api/v1/health/live").status_code == 200
    assert client.get("/api/v1/health/ready?require_llm=true").status_code == 503


def test_read_only_demo_blocks_mutations_but_keeps_qa(monkeypatch):
    monkeypatch.setattr(main, "settings", replace(main.settings, demo_read_only=True))
    client = TestClient(app)
    assert client.delete("/api/v1/papers/any").status_code == 403
    assert client.post("/api/v1/papers").status_code == 403
    assert client.post("/api/v1/agent/run", json={"question": "compute"}).status_code == 403
    assert client.get("/api/v1/papers").status_code == 200
    assert client.post("/api/v1/qa/ask", json={"question": "missing evidence"}).status_code == 200
