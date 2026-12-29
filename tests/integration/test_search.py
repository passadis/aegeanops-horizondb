"""Milestone 3: the typed read functions agents will call, tested before any agent exists.

Run as the roles that will call them (agent_read, api_writer), never as the admin. Ground truth comes from
eval.fault_truth, which no app role can read. Thresholds are floors set before the first measured run and can be
overridden by env; the measured values go in BLOG_NOTES. search_faults calls ai.embed once per query (approved
milestone 3 query embeddings); the DiskANN recall test reuses stored embeddings and calls no model.
"""
import os
import random

import pytest

import aegean_seed
from dbhelpers import DENIED, LIVE, as_role, one

pytestmark = pytest.mark.skipif(not LIVE, reason="needs AEGEANOPS_PGHOST and AEGEANOPS_PGUSER")
BAD_ARG = "22023"
SEARCH = "SELECT id, component_code, vessel_class, severity, reported_at FROM ops.search_faults(%s, %s)"


def floor(name, default):
    return float(os.environ.get(name, default))


def truth_ids(db, **where):
    cond = " AND ".join(f"{k} = %s" for k in where)
    return {r[0] for r in db.execute(f"SELECT fault_id FROM eval.fault_truth WHERE {cond}", tuple(where.values())).fetchall()}


# --- scenario 3: the rare, exact code -------------------------------------------------------------------------

def test_rare_code_hybrid_top4(db):
    rows = as_role(db, "agent_read", SEARCH, ("steering feels off STG-417", 10))
    assert isinstance(rows, list), rows
    assert {r[0] for r in rows[:4]} == truth_ids(db, error_code="STG-417")


def test_rare_code_exact_lookup(db):
    rows = as_role(db, "agent_read", "SELECT id FROM ops.faults_by_error_code(%s)", ("stg-417",))
    assert {r[0] for r in rows} == truth_ids(db, error_code="STG-417")


# --- semantic recall without shared keywords ------------------------------------------------------------------

@pytest.mark.parametrize("query, component", [
    ("rudder is not answering the helm properly when we turn", "STG"),
    ("sea water seeping in where the propeller shaft leaves the hull", "SHAFT"),
])
def test_semantic_precision_at_10(db, query, component):
    rows = as_role(db, "agent_read", SEARCH, (query, 10))
    assert isinstance(rows, list), rows
    hits = len({r[0] for r in rows} & truth_ids(db, component_code=component))
    assert hits / 10 >= floor("AEGEANOPS_MIN_SEMANTIC_P10", "0.7"), (query, hits)


# --- filters are applied inside each candidate set ------------------------------------------------------------

def test_filters_hold(db):
    since = one(db, "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY reported_at) FROM ops.fault_reports")[0]
    rows = as_role(db, "agent_read",
                   "SELECT vessel_class, severity, reported_at FROM ops.search_faults(%s, 20, p_vessel_class => %s, "
                   "p_severity => %s, p_since => %s)",
                   ("ballast pump motor overheating", "Meltemi-class fast ferry", ["high", "critical"], since))
    assert isinstance(rows, list) and rows, rows
    assert all(r[0] == "Meltemi-class fast ferry" and r[1] in ("high", "critical") and r[2] >= since for r in rows)


def test_component_filter_returns_k(db):
    rows = as_role(db, "agent_read", "SELECT component_code FROM ops.search_faults(%s, 10, p_component_code => %s)",
                   ("making a strange noise", "BALL"))
    assert len(rows) == 10 and {r[0] for r in rows} == {"BALL"}  # 14 BALL rows exist: a filter inside, not after


@pytest.mark.parametrize("args, kw", [
    (("", 10), ""), (("x", 0), ""), (("x", 51), ""),
    (("x", 10), ", p_severity => ARRAY['urgent']"), (("x", 10), ", p_component_code => 'bad code;'"),
])
def test_search_rejects_bad_arguments(db, args, kw):
    assert as_role(db, "agent_read", f"SELECT * FROM ops.search_faults(%s, %s{kw})", args) == BAD_ARG


# --- parts: scenario 1 (substitute) and scenario 2 (last unit) -------------------------------------------------

def test_substitute_when_out_of_stock(db):
    rows = as_role(db, "agent_read",
                   "SELECT part_no, relation, depot, qty_available FROM ops.part_options(%s)", ("HP-4471",))
    req = [r for r in rows if r[1] == "requested"]
    sub = [r for r in rows if r[1] == "substitute"]
    assert req and sum(r[3] or 0 for r in req) == 0       # seed: HP-4471 has nothing on hand, and nothing to reserve
    # The substitute's stock is live (demo approvals reserve it): compare with the table, not with seed numbers.
    live = {(r[0], r[1]) for r in db.execute(
        "SELECT depot, qty_on_hand - qty_reserved FROM ops.inventory WHERE part_no = 'HP-4479'").fetchall()}
    assert {(r[2], r[3]) for r in sub if r[0] == "HP-4479"} == live
    assert one(db, "SELECT qty_on_hand FROM ops.inventory WHERE part_no = 'HP-4479' AND depot = 'Depot North'")[0] == 3


def test_last_unit(db):
    """Seed scarcity: one BR-6620 on hand in the whole fleet; availability is on hand minus reserved, live."""
    rows = as_role(db, "agent_read", "SELECT depot, qty_on_hand, qty_reserved, qty_available FROM ops.part_availability(%s)", ("BR-6620",))
    assert sum(r[1] for r in rows) == 1
    assert all(r[3] == r[1] - r[2] for r in rows)


def test_component_parts_graph_matches_relational(db):
    for code in ("STG", "BT", "HVAC"):
        g = as_role(db, "agent_read", "SELECT part_no FROM ops.component_parts_graph(%s)", (code,))
        rel = one(db, "SELECT array_agg(part_no ORDER BY part_no) FROM ops.component_parts WHERE component_code = %s", (code,))[0]
        assert [r[0] for r in g] == rel


@pytest.mark.parametrize("fn", ["ops.part_availability", "ops.part_options", "ops.component_parts_graph"])
def test_parts_reject_bad_codes(db, fn):
    assert as_role(db, "agent_read", f"SELECT * FROM {fn}(%s)", ("x'); DROP TABLE ops.parts; --",)) == BAD_ARG


# --- who may call what ------------------------------------------------------------------------------------------

def test_agent_propose_reads_parts_but_not_faults(db):
    # Milestone 4: the parts agent reads parts, stock and the graph through the typed functions; never fault data.
    for sql in ("SELECT * FROM ops.search_faults('steering', 5)", "SELECT * FROM ops.faults_by_error_code('STG-417')"):
        assert as_role(db, "agent_propose", sql) == DENIED, sql
    for sql in ("SELECT * FROM ops.part_options('HP-4471')", "SELECT * FROM ops.part_availability('BR-6620')",
                "SELECT * FROM ops.component_parts_graph('BALL')"):
        rows = as_role(db, "agent_propose", sql)
        assert isinstance(rows, list) and rows, sql


def test_api_writer_can_search(db):
    assert isinstance(as_role(db, "api_writer", "SELECT id FROM ops.faults_by_error_code('STG-417')"), list)


# --- DiskANN recall against exact search (stored embeddings as queries: no model calls) ------------------------

def test_diskann_recall_at_10(db):
    ids = [r[0] for r in db.execute("SELECT id FROM ops.fault_search ORDER BY id").fetchall()]
    sample = random.Random(aegean_seed.SEED).sample(ids, 20)
    knn = "SELECT id FROM ops.fault_search WHERE id <> %s ORDER BY embedding <=> (SELECT embedding FROM ops.fault_search WHERE id = %s) LIMIT 10"
    recalls = []
    with db.transaction():
        db.execute(knn, (sample[0], sample[0]))  # warm: loads pg_diskann in this connection so its GUCs exist
        db.execute("SET LOCAL diskann.iterative_search TO 'strict_order'")
        def plan(q):
            return "\n".join(r[0] for r in db.execute("EXPLAIN " + knn, (q, q)).fetchall())

        for i, q in enumerate(sample):
            db.execute("SET LOCAL enable_seqscan = off")
            db.execute("SET LOCAL enable_indexscan = on")
            if i == 0:
                assert "fault_search_embedding_diskann" in plan(q)  # the ANN path really uses DiskANN
            ann = {r[0] for r in db.execute(knn, (q, q)).fetchall()}
            db.execute("SET LOCAL enable_seqscan = on")
            db.execute("SET LOCAL enable_indexscan = off")
            if i == 0:
                assert "diskann" not in plan(q)  # and the reference path is an exact scan
            exact = {r[0] for r in db.execute(knn, (q, q)).fetchall()}
            recalls.append(len(ann & exact) / 10)
    assert sum(recalls) / len(recalls) >= floor("AEGEANOPS_MIN_DISKANN_RECALL", "0.95"), recalls
