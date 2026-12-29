"""The web UI's edge (no network, no database): its files and /config.json are public and carry a strict CSP; every
data route still needs a token; the triage stream turns an agent failure into an error event, not a broken stream;
and the UI never renders untrusted text as markup."""
import json
import os
import pathlib
import re
import sys
import uuid

import pytest
from fastapi import HTTPException

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app" / "api"))
os.environ.setdefault("AEGEANOPS_TENANT_ID", str(uuid.uuid4()))
os.environ.setdefault("AEGEANOPS_API_CLIENT_ID", str(uuid.uuid4()))
os.environ.setdefault("AEGEANOPS_PGHOST", "unused.invalid")
os.environ.setdefault("AEGEANOPS_PGUSER", "unused")
from fastapi.testclient import TestClient  # noqa: E402

from aegeanops_api import main  # noqa: E402

client = TestClient(main.app)   # not entered as a context manager: no lifespan, so no database pool
WEB = ROOT / "app" / "api" / "aegeanops_api" / "web"


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/static/app.css"])
def test_ui_files_public_with_csp(path):
    r = client.get(path)
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"


def test_config_has_ids_only():
    r = client.get("/config.json")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"tenant_id", "client_id", "scope", "version"}
    assert body["scope"] == f"api://{body['client_id']}/Faults.ReadWrite"


def test_server_timing_header():
    assert client.get("/healthz").headers["server-timing"].startswith("db;dur=0.0")


@pytest.mark.parametrize("method,path", [
    ("GET", "/stats"), ("GET", "/vessels"), ("GET", "/faults/recent"), ("GET", "/faults/7"),
    ("GET", "/faults/search?q=pump"), ("GET", "/components/BT/graph"), ("GET", "/parts/HP-4479/availability"),
    ("GET", "/proposals"), ("GET", "/proposals/3"), ("POST", "/faults/7/triage/stream"), ("POST", "/proposals/3/approve"),
])
def test_data_routes_need_a_token(method, path):
    r = client.request(method, path)
    assert r.status_code == 401


def test_stream_reports_agent_failure_as_event(monkeypatch):
    def boom(name, body):
        raise HTTPException(502, f"agent {name} failed (500)")
    monkeypatch.setattr(main, "invoke_agent", boom)
    main.app.dependency_overrides[main.current_user] = lambda: main.User(uuid.uuid4(), "tester")
    try:
        r = client.post("/faults/7/triage/stream")
    finally:
        main.app.dependency_overrides.clear()
    events = [json.loads(x) for x in r.text.splitlines()]
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    assert events[0] == {"stage": "fault-desk", "state": "running"}
    assert events[-1]["stage"] == "error" and events[-1]["status"] == 502


def test_blocked_agent_a_skips_agent_b(monkeypatch):
    called = []

    def fake(name, body):
        called.append(name)
        return {"fault_id": 7, "diagnosis": None, "blocked": {"by": "azure_content_filter", "stage": "fault-desk"}}
    monkeypatch.setattr(main, "invoke_agent", fake)
    events = list(main.triage_steps(7))
    assert called == ["fault-desk"]
    assert events[-1]["stage"] == "done" and events[-1]["proposal_id"] is None


def test_ui_never_renders_markup():
    """Untrusted text (transcripts, model output) must only reach the page as text nodes."""
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function", js)
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", html), "inline scripts would be blocked by the CSP"
    assert " style=" not in html


@pytest.mark.parametrize("query, expected", [("q=pump", False), ("q=pump&rerank=true", True), ("q=pump&rerank=false", False)])
def test_search_passes_rerank_flag(monkeypatch, query, expected):
    """Reranking is opt-in per request and reaches the SQL function as a bound parameter, never as SQL text."""
    seen = {}

    def fake_run(sql, params, one=False):
        seen.update(sql=sql, params=params)
        return []
    monkeypatch.setattr(main, "run", fake_run)
    main.app.dependency_overrides[main.current_user] = lambda: main.User(uuid.uuid4(), "tester")
    try:
        r = client.get(f"/faults/search?{query}")
    finally:
        main.app.dependency_overrides.clear()
    assert r.status_code == 200 and r.json() == []
    assert "p_rerank => %(rerank)s" in seen["sql"] and seen["params"]["rerank"] is expected


def test_search_hit_carries_rerank_fields():
    hit = main.SearchHit(id=1, rrf_score=0.03, bm25_rank=1, vec_rank=None, code_rank=None, vessel_code="V", vessel_class="C",
                         engine_model="E", severity="low", reported_at="2026-12-28T00:00:00Z", component_code=None,
                         error_code=None, transcript="t", fused_rank=3, rerank_rank=1, rerank_score=0.91,
                         rerank_status="reranked")
    assert (hit.fused_rank, hit.rerank_rank, hit.rerank_status) == (3, 1, "reranked")
