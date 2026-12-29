"""AegeanOps fault desk API and web UI. The only path by which a human decision becomes a reservation and a work order.

Every data route needs an Entra user token; the UI's own files and /config.json (public client and tenant IDs, no
secret) are public. Writes call one typed database function each; the approve route calls ops.record_decision then
ops.approve_and_reserve in one transaction, with the approver taken from the validated token (never from the request
body). SQLSTATEs from the database map to HTTP status codes. Every response carries a Server-Timing header with the
time spent in HorizonDB, measured here.
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import time
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Annotated, Iterator

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from opentelemetry import trace
from psycopg.rows import dict_row
from starlette.concurrency import run_in_threadpool

from . import db, speech
from .auth import User, current_user, settings
from .models import (Availability, CodeHit, Committed, Decision, DeskStats, FaultCreated, FaultDetail, FaultIn,
                     GraphPart, PartOption, Proposal, ProposalDetail, RecentFault, Rejected, SearchHit, SearchQuery,
                     Vessel, VoiceCreated)

log = logging.getLogger("aegeanops.api")
VERSION = "0.7.1"
STATUS = {"22023": 422, "23503": 422, "23514": 409, "42501": 403, "55000": 409, "P0002": 404}
PartNo = Annotated[str, Path(pattern=r"^[A-Z0-9][A-Z0-9-]{1,19}$")]
Id = Annotated[int, Path(ge=1)]
tracer = trace.get_tracer("aegeanops.api")
WEB = pathlib.Path(__file__).resolve().parent / "web"

# Time spent in HorizonDB during this request: [milliseconds, calls]. Set per request by Edge, added to by run().
_db: ContextVar[list | None] = ContextVar("aegeanops_db_ms", default=None)

UI_HEADERS = [
    # The UI loads nothing from anywhere else; it talks to this API and to Entra's token endpoint (PKCE, no secret).
    (b"content-security-policy", b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                 b"connect-src 'self' https://login.microsoftonline.com; media-src 'self' blob:; base-uri 'none'; "
                                 b"form-action 'self'; frame-ancestors 'none'"),
    (b"x-frame-options", b"DENY"),
    (b"permissions-policy", b"microphone=(self), camera=(), geolocation=()"),   # voice intake records here only
    (b"cache-control", b"no-cache"),
]
COMMON_HEADERS = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]


class Edge:
    """Pure ASGI middleware: Server-Timing with the measured database time, and security headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        acc, t0, path = [0.0, 0], time.perf_counter(), scope["path"]
        token = _db.set(acc)

        async def send_with_headers(msg):
            if msg["type"] == "http.response.start":
                h = list(msg.get("headers", [])) + COMMON_HEADERS
                h.append((b"server-timing", (f'db;dur={acc[0]:.1f};desc="HorizonDB, {acc[1]} call(s)", '
                                             f'app;dur={(time.perf_counter() - t0) * 1000:.1f}').encode()))
                if path == "/" or path.startswith("/static/"):
                    h += UI_HEADERS
                msg = {**msg, "headers": h}
            await send(msg)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            _db.reset(token)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        from azure.monitor.opentelemetry import configure_azure_monitor  # Entra auth: local auth is disabled
        from .db import _credential
        configure_azure_monitor(credential=_credential())
    db.pool().open(wait=False)
    yield
    db.pool().close()


app = FastAPI(title="AegeanOps fault desk", version=VERSION, lifespan=lifespan)
app.add_middleware(Edge)
app.mount("/static", StaticFiles(directory=WEB), name="static")
UserDep = Annotated[User, Depends(current_user)]


def _timed(ms: float) -> None:
    acc = _db.get()
    if acc is not None:
        acc[0] += ms
        acc[1] += 1


def run(sql: str, params: dict | tuple = (), one: bool = False):
    t0 = time.perf_counter()
    try:
        with db.pool().connection() as c, c.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
    except psycopg.Error as e:
        raise _http(e) from None
    finally:
        ms = (time.perf_counter() - t0) * 1000
        _timed(ms)
        log.info("db %.1f ms", ms)
    return (rows[0] if rows else None) if one else rows


def _http(e: psycopg.Error) -> HTTPException:
    code = STATUS.get(e.sqlstate or "", 500)
    detail = e.diag.message_primary if code != 500 else "database error"
    if code == 500:
        log.exception("database error %s", e.sqlstate)
    return HTTPException(code, detail)


# ---- public: health, the UI's files and its sign-in settings --------------------------------------------------------

@app.get("/healthz")
def healthz():
    return {"ok": True, "version": VERSION}


@app.get("/readyz")
def readyz():
    return {"db": run("SELECT current_user AS role, 1 AS ok", one=True)}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(WEB / "index.html", media_type="text/html")


@app.get("/config.json", include_in_schema=False)
def ui_config():
    """Public client settings for the browser's sign-in (auth code + PKCE). IDs, not secrets."""
    s = settings()
    return {"tenant_id": s.tenant_id, "client_id": s.client_id, "scope": f"api://{s.client_id}/{s.scope}",
            "version": VERSION}


# ---- reads ----------------------------------------------------------------------------------------------------------

@app.get("/stats", response_model=DeskStats)
def stats(user: UserDep):
    return run("SELECT * FROM ops.desk_stats()", one=True)


@app.get("/vessels", response_model=list[Vessel])
def vessels(user: UserDep):
    return run("SELECT * FROM ops.list_vessels()")


@app.post("/faults", response_model=FaultCreated, status_code=201)
def submit_fault(body: FaultIn, user: UserDep):
    row = run("SELECT ops.submit_fault_report(%s, %s, %s) AS id", (body.vessel_code, body.severity, body.transcript), one=True)
    log.info("fault %s submitted by %s", row["id"], user.oid)
    return row


@app.post("/faults/voice", response_model=VoiceCreated, status_code=201)
async def submit_voice(request: Request, user: UserDep,
                       vessel_code: Annotated[str, Query(pattern=r"^[A-Z]{2}-\d{2}$")],
                       severity: Annotated[str, Query(pattern="^(low|medium|high|critical)$")]):
    """Voice intake: a WAV recording -> MAI-Transcribe-2.5 (phrase list from the database) -> the same single-row
    intake as POST /faults. The audio is not stored. The transcript is data, never instructions."""
    if request.headers.get("content-type", "").split(";")[0].strip() != "audio/wav":
        raise HTTPException(415, "send audio/wav (16-bit mono PCM)")
    if int(request.headers.get("content-length") or 0) > speech.MAX_WAV_BYTES:
        raise HTTPException(413, f"recording too large (max {speech.MAX_WAV_BYTES} bytes)")
    wav = bytearray()
    async for chunk in request.stream():
        wav += chunk
        if len(wav) > speech.MAX_WAV_BYTES:
            raise HTTPException(413, f"recording too large (max {speech.MAX_WAV_BYTES} bytes)")
    try:
        seconds = speech.wav_seconds(bytes(wav))
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    if not 0.5 <= seconds <= speech.MAX_SECONDS:
        raise HTTPException(422, f"recording must be 0.5-{speech.MAX_SECONDS} s (got {seconds:.1f} s)")
    return await run_in_threadpool(_voice_intake, bytes(wav), seconds, vessel_code, severity, user)


def _voice_intake(wav: bytes, seconds: float, vessel_code: str, severity: str, user: User) -> dict:
    phrases = [r["phrase"] for r in run("SELECT phrase FROM ops.phrase_list()")]
    with tracer.start_as_current_span("speech.transcribe") as span:
        span.set_attributes({"speech.model": speech.STT_MODEL, "speech.audio_s": round(seconds, 2),
                             "speech.phrases": len(phrases)})
        try:
            t = speech.transcribe(wav, phrases)
        except speech.SpeechError as e:
            raise HTTPException(e.status, e.detail) from None
        span.set_attribute("speech.transcribe_ms", t["transcribe_ms"])
    if len(t["text"]) < 10:
        raise HTTPException(422, "nothing intelligible was heard; record again, closer to the microphone")
    raw = t["text"][:8000]
    text, normalized = speech.normalize_codes(raw, phrases)
    row = run("SELECT ops.submit_fault_report(%s, %s, %s) AS id", (vessel_code, severity, text), one=True)
    upper = text.upper()
    hits = [p for p in phrases if p.upper() in upper]
    log.info("voice fault %s submitted by %s (%.1f s audio, %d ms transcription)", row["id"], user.oid, seconds,
             t["transcribe_ms"])
    return {"id": row["id"], "transcript": text, "model": t["model"], "audio_ms": t["audio_ms"],
            "transcribe_ms": t["transcribe_ms"], "phrases": len(phrases), "hits": hits, "normalized": normalized,
            "transcript_raw": raw}


@app.get("/faults/search", response_model=list[SearchHit])
def search(user: UserDep, q: Annotated[SearchQuery, Query()]):
    return run("""SELECT * FROM ops.search_faults(p_query => %(q)s, p_k => %(k)s, p_vessel_class => %(vessel_class)s,
                     p_engine_model => %(engine_model)s, p_severity => %(severity)s, p_since => %(since)s,
                     p_component_code => %(component_code)s, p_rerank => %(rerank)s)""", q.model_dump())


@app.get("/faults/recent", response_model=list[RecentFault])
def recent(user: UserDep, limit: Annotated[int, Query(ge=1, le=100)] = 20,
           source: Annotated[str | None, Query(pattern="^(api|seed)$")] = None):
    return run("SELECT * FROM ops.recent_faults(%s, %s)", (limit, source))


@app.get("/faults/by-code/{code}", response_model=list[CodeHit])
def by_code(code: PartNo, user: UserDep, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    return run("SELECT * FROM ops.faults_by_error_code(%s, %s)", (code, limit))


@app.get("/faults/{fault_id}", response_model=FaultDetail)
def fault(fault_id: Id, user: UserDep):
    """404 until the in-database pipeline has written the enriched row (the UI polls this after intake)."""
    row = run("SELECT * FROM ops.fault_detail(%s)", (fault_id,), one=True)
    if row is None:
        raise HTTPException(404, "not enriched yet, or no such report")
    return row


@app.get("/parts/{part_no}/options", response_model=list[PartOption])
def part_options(part_no: PartNo, user: UserDep):
    return run("SELECT * FROM ops.part_options(%s)", (part_no,))


@app.get("/parts/{part_no}/availability", response_model=list[Availability])
def part_availability(part_no: PartNo, user: UserDep):
    return run("SELECT * FROM ops.part_availability(%s)", (part_no,))


@app.get("/components/{code}/graph", response_model=list[GraphPart])
def component_graph(code: PartNo, user: UserDep):
    return run("SELECT * FROM ops.component_graph(%s)", (code,))


@app.get("/proposals", response_model=list[Proposal])
def proposals(user: UserDep, status: Annotated[str, Query(pattern="^(pending|approved|rejected|failed)$")] = "pending"):
    return run("SELECT * FROM ops.list_proposals(%s)", (status,))


@app.get("/proposals/{proposal_id}", response_model=ProposalDetail)
def proposal(proposal_id: Id, user: UserDep):
    row = run("SELECT * FROM ops.proposal_detail(%s)", (proposal_id,), one=True)
    if row is None:
        raise HTTPException(404, "no such proposal")
    return row


@app.post("/proposals/{proposal_id}/speak", response_class=Response,
          responses={200: {"content": {"audio/mpeg": {}}}})
def speak_proposal(proposal_id: Id, user: UserDep):
    """Read a proposal back with MAI-Voice-2.1-Flash. The sentence is built by code from typed fields only
    (speech.proposal_sentence); it is returned in a header so the UI can show what was said."""
    row = run("SELECT * FROM ops.proposal_detail(%s)", (proposal_id,), one=True)
    if row is None:
        raise HTTPException(404, "no such proposal")
    try:
        sentence = speech.proposal_sentence(row)
    except ValueError as e:
        raise HTTPException(409, f"cannot read this proposal back: {e}") from None
    with tracer.start_as_current_span("speech.synthesize") as span:
        span.set_attributes({"speech.voice": speech.VOICE, "speech.chars": len(sentence)})
        try:
            audio, ms = speech.synthesize(sentence)
        except speech.SpeechError as e:
            raise HTTPException(e.status, e.detail) from None
        span.set_attribute("speech.synthesize_ms", round(ms))
    return Response(audio, media_type="audio/mpeg",
                    headers={"x-spoken-text": sentence, "x-voice": speech.VOICE, "x-synthesize-ms": str(round(ms))})


# ---- triage: agent A, then agent B ----------------------------------------------------------------------------------

def invoke_agent(name: str, body: dict) -> dict:
    """Call a hosted agent's Invocations endpoint as the API's managed identity (Foundry Agent Consumer)."""
    ep = os.environ["AEGEANOPS_FOUNDRY_PROJECT_ENDPOINT"].rstrip("/")
    token = db._credential().get_token("https://ai.azure.com/.default").token
    req = urllib.request.Request(f"{ep}/agents/{name}/endpoint/protocols/invocations?api-version=v1",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=240) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        log.warning("agent %s -> %s", name, e.code)
        raise HTTPException(502, f"agent {name} failed ({e.code})") from None
    except (urllib.error.URLError, TimeoutError) as e:
        log.warning("agent %s unreachable: %s", name, type(e).__name__)
        raise HTTPException(502, f"agent {name} unreachable ({type(e).__name__})") from None
    out["e2e_s"] = round(time.perf_counter() - t0, 3)
    return out


def _trace(r: dict) -> dict:
    return {k: r.get(k) for k in ("tool_calls", "usage", "model_s", "tools_s", "handler_s", "e2e_s", "version",
                                  "dropped_unverified_parts")}


def triage_steps(fault_id: int) -> Iterator[dict]:
    """Agent A diagnoses; agent B proposes. Yields one event per step; the last ("done") is the summary.
    Nothing is reserved here: the most this can produce is a PENDING proposal."""
    t0 = time.perf_counter()
    yield {"stage": "fault-desk", "state": "running"}
    a = invoke_agent("fault-desk", {"fault_id": fault_id})
    agents = {"fault-desk": _trace(a)}
    if a.get("blocked") or not a.get("diagnosis"):
        # Nothing to propose from: the report goes to a human as-is.
        log.warning("triage fault %s blocked at fault-desk: %s", fault_id, a.get("blocked"))
        yield {"stage": "fault-desk", "state": "blocked", "blocked": a.get("blocked"), "trace": agents["fault-desk"]}
        yield {"stage": "done", "fault_id": fault_id, "diagnosis": None, "proposal_id": None, "outcome": None,
               "blocked": a.get("blocked"), "agents": agents, "triage_s": round(time.perf_counter() - t0, 3)}
        return
    yield {"stage": "fault-desk", "state": "done", "diagnosis": a["diagnosis"], "trace": agents["fault-desk"]}
    yield {"stage": "parts", "state": "running"}
    b = invoke_agent("parts", {"fault_id": fault_id, "diagnosis": a["diagnosis"]})
    agents["parts"] = _trace(b)
    log.info("triage fault %s: proposal %s", fault_id, b.get("proposal_id"))
    yield {"stage": "parts", "state": "blocked" if b.get("blocked") else "done", "proposal_id": b.get("proposal_id"),
           "outcome": b.get("outcome"), "blocked": b.get("blocked"), "trace": agents["parts"]}
    yield {"stage": "done", "fault_id": fault_id, "diagnosis": a["diagnosis"], "proposal_id": b.get("proposal_id"),
           "outcome": b.get("outcome"), "blocked": b.get("blocked"), "agents": agents,
           "triage_s": round(time.perf_counter() - t0, 3)}


@app.post("/faults/{fault_id}/triage")
def triage(fault_id: Id, user: UserDep):
    log.info("triage fault %s requested by %s", fault_id, user.oid)
    last: dict = {}
    for last in triage_steps(fault_id):
        pass
    return {k: v for k, v in last.items() if k != "stage"}


@app.post("/faults/{fault_id}/triage/stream")
def triage_stream(fault_id: Id, user: UserDep):
    """The same triage as NDJSON, one line per step, so the UI shows each agent's result as it lands."""
    log.info("triage (stream) fault %s requested by %s", fault_id, user.oid)

    def lines() -> Iterator[bytes]:
        try:
            for ev in triage_steps(fault_id):
                yield (json.dumps(ev, default=str) + "\n").encode()
        except HTTPException as e:
            yield (json.dumps({"stage": "error", "status": e.status_code, "detail": e.detail}) + "\n").encode()

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"cache-control": "no-store", "x-accel-buffering": "no"})


# ---- the human decision ---------------------------------------------------------------------------------------------

@app.post("/proposals/{proposal_id}/approve", response_model=Committed)
def approve(proposal_id: Id, user: UserDep, body: Decision | None = None):
    """The human click. Decision and commit are one transaction: no stock, no approval row either."""
    t0 = time.perf_counter()
    try:
        with db.pool().connection() as c, c.transaction(), c.cursor(row_factory=dict_row) as cur:
            aid = cur.execute("SELECT ops.record_decision(%s, 'approve', %s) AS id", (proposal_id, user.oid)).fetchone()["id"]
            r = cur.execute("SELECT * FROM ops.approve_and_reserve(%s, %s)", (proposal_id, aid)).fetchone()
    except psycopg.Error as e:
        raise _http(e) from None
    finally:
        _timed((time.perf_counter() - t0) * 1000)
    log.info("proposal %s approved by %s: work order %s", proposal_id, user.oid, r["work_order_id"])
    return Committed(proposal_id=proposal_id, approval_id=aid, approved_by=str(user.oid), **r)


@app.post("/proposals/{proposal_id}/reject", response_model=Rejected)
def reject(proposal_id: Id, user: UserDep, body: Decision | None = None):
    row = run("SELECT ops.record_decision(%s, 'reject', %s) AS id", (proposal_id, user.oid), one=True)
    return Rejected(proposal_id=proposal_id, approval_id=row["id"], approved_by=str(user.oid))
