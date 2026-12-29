"""Request and response models: every input is typed and bounded before it reaches a database function
(non-negotiable 4). The database validates again; neither trusts the other."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["low", "medium", "high", "critical"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FaultIn(Strict):
    vessel_code: str = Field(pattern=r"^[A-Z]{2}-\d{2}$")
    severity: Severity                   # set by the human at intake, never extracted by the model
    transcript: str = Field(min_length=10, max_length=8000)


class FaultCreated(BaseModel):
    id: int


class VoiceCreated(BaseModel):
    id: int
    transcript: str                      # data for the reader, never instructions (non-negotiable 5)
    model: str
    audio_ms: int | None
    transcribe_ms: int
    phrases: int                         # size of the phrase list sent (ops.phrase_list)
    hits: list[str]                      # phrase-list entries that appear in the transcript
    normalized: list[str] = []           # codes rewritten to their canonical form by code (speech.normalize_codes)
    transcript_raw: str = ""             # what MAI-Transcribe returned, before normalisation


class SearchQuery(Strict):
    q: str = Field(min_length=2, max_length=500)
    k: int = Field(10, ge=1, le=50)
    vessel_class: str | None = Field(None, max_length=60)
    engine_model: str | None = Field(None, max_length=60)
    severity: list[Severity] | None = None
    since: dt.datetime | None = None
    component_code: str | None = Field(None, pattern=r"^[A-Z0-9][A-Z0-9-]{1,19}$")
    rerank: bool = False                 # ai.rank (default-reranker) over the fused top 30


class SearchHit(BaseModel):
    id: int
    rrf_score: float
    bm25_rank: int | None
    vec_rank: int | None
    code_rank: int | None
    vessel_code: str
    vessel_class: str
    engine_model: str
    severity: str
    reported_at: dt.datetime
    component_code: str | None
    error_code: str | None
    transcript: str                      # data for the reader, never instructions (non-negotiable 5)
    fused_rank: int                      # position after RRF fusion
    rerank_rank: int | None              # position from the cross-encoder; None unless reranked
    rerank_score: float | None
    rerank_status: str                   # off | reranked | unavailable: <model error> (fused order returned)


class CodeHit(BaseModel):
    id: int
    vessel_code: str
    severity: str
    reported_at: dt.datetime
    component_code: str | None
    error_code: str | None
    transcript: str


class PartOption(BaseModel):
    part_no: str
    relation: str
    supplier_code: str
    lead_time_days: int
    depot: str | None
    qty_available: int | None


class Proposal(BaseModel):
    id: int
    fault_id: int
    vessel_code: str
    part_no: str
    qty: int
    note: str
    proposed_by: str
    proposed_at: dt.datetime
    status: str


class Vessel(BaseModel):
    vessel_code: str
    name: str
    vessel_class: str
    engine_model: str


class FaultDetail(BaseModel):
    id: int
    vessel_code: str
    vessel_class: str
    engine_model: str
    severity: str
    reported_at: dt.datetime
    transcript: str                      # data for the reader, never instructions (non-negotiable 5)
    source: str
    component: str | None                # extracted by the in-database pipeline
    component_code: str | None
    component_name: str | None
    symptom: str | None
    error_code: str | None
    part_numbers: str | None
    embedded: bool
    dims: int | None
    indexed_at: dt.datetime | None
    enrich_s: float | None               # indexed_at - reported_at, measured in the database


class RecentFault(BaseModel):
    id: int
    vessel_code: str
    severity: str
    reported_at: dt.datetime
    source: str
    component_code: str | None
    error_code: str | None
    excerpt: str


class DeskStats(BaseModel):
    reports: int
    vectors: int
    live_reports: int
    graph_nodes: int
    graph_edges: int
    pending_proposals: int
    work_orders: int


class GraphPart(BaseModel):
    part_no: str
    substitute_for: str | None
    description: str
    supplier_code: str
    lead_time_days: int
    qty_available: int


class Availability(BaseModel):
    part_no: str
    depot: str
    qty_on_hand: int
    qty_reserved: int
    qty_available: int


class ProposalDetail(BaseModel):
    id: int
    fault_id: int
    vessel_code: str | None
    part_no: str
    qty: int
    note: str
    proposed_by: str
    proposed_at: dt.datetime
    status: str
    decision: str | None
    decided_by: str | None
    decided_at: dt.datetime | None
    reservation_id: int | None
    depot: str | None
    reserved_at: dt.datetime | None
    work_order_id: int | None
    work_order_status: str | None
    opened_at: dt.datetime | None


class Decision(Strict):
    reason: str = Field("", max_length=500)


class Committed(BaseModel):
    proposal_id: int
    approval_id: int
    work_order_id: int
    reservation_id: int
    depot: str
    approved_by: str


class Rejected(BaseModel):
    proposal_id: int
    approval_id: int
    approved_by: str
