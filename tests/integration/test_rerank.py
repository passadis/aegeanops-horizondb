"""Semantic reranking in ops.search_faults (migrations 0018, 0020): ai.rank with default-reranker over the fused top N.

The managed reranker is rate limited (measured 2026-12-28, BLOG_NOTES: about one call before a 429 asking to wait
6-30 s), so a reranked search returns either rerank_status 'reranked' or 'unavailable: ...' with the fused order.
These tests check the invariants of each outcome, and one test waits for a real reranked answer. Model calls: about
six ai.rank and a few ai.embed calls per run.
"""
import time

import pytest

from dbhelpers import DENIED, LIVE, as_role, one

pytestmark = pytest.mark.skipif(not LIVE, reason="needs AEGEANOPS_PGHOST and AEGEANOPS_PGUSER")
BAD_ARG = "22023"
SIG = "ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer, boolean, integer)"
COLS = "id, fused_rank, rerank_rank, rerank_score, rerank_status, component_code, error_code"
QUERY = "steering feels off STG-417"


def search(db, role, query, k=5, rerank=False, pool=30, component=None):
    return as_role(db, role,
                   f"SELECT {COLS} FROM ops.search_faults(p_query => %s, p_k => %s, p_component_code => %s, "
                   "p_rerank => %s, p_rerank_pool => %s)", (query, k, component, rerank, pool))


def check_outcome(rows, k, pool):
    """The invariants of a reranked search, whichever way the model call went."""
    assert isinstance(rows, list) and len(rows) == k, rows
    statuses = {r[4] for r in rows}
    assert len(statuses) == 1, statuses
    status = statuses.pop()
    if status == "reranked":
        assert [r[2] for r in rows] == list(range(1, k + 1))
        scores = [r[3] for r in rows]
        assert scores == sorted(scores, reverse=True) and all(s is not None for s in scores)
        assert all(1 <= r[1] <= pool for r in rows)          # only fused candidates are reranked
    else:
        assert status.startswith("unavailable: "), status
        assert [r[1] for r in rows] == list(range(1, k + 1))  # the fused order, as without reranking
        assert all(r[2] is None and r[3] is None for r in rows)
    return status


def test_off_is_the_fused_order(db):
    rows = search(db, "api_writer", QUERY, k=5)
    assert [r[1] for r in rows] == [1, 2, 3, 4, 5]
    assert all(r[2] is None and r[3] is None and r[4] == "off" for r in rows)


def test_rerank_outcome_is_consistent(db):
    check_outcome(search(db, "agent_read", QUERY, k=5, rerank=True), 5, 30)


def test_rerank_reorders_when_the_model_answers(db):
    """Retries a throttled call (up to ~2 minutes) so the reranked path itself is exercised."""
    for attempt in range(5):
        rows = search(db, "api_writer", "rudder is not answering the helm properly when we turn", k=10, rerank=True)
        if check_outcome(rows, 10, 30) == "reranked":
            assert all(r[5] == "STG" for r in rows)            # every reranked hit is a steering fault
            return
        time.sleep(30)
    pytest.fail("default-reranker answered 429 for five attempts in ~2.5 minutes")


def test_no_candidates_no_model_call(db):
    """An unmatched filter retrieves nothing, so there's nothing to rerank and no ai.rank call."""
    assert search(db, "api_writer", QUERY, k=5, rerank=True, component="ZZ") == []


@pytest.mark.parametrize("pool", [4, 51])
def test_bad_pool(db, pool):
    assert search(db, "api_writer", QUERY, k=5, rerank=True, pool=pool) == BAD_ARG


def test_null_rerank_flag(db):
    assert as_role(db, "api_writer", "SELECT * FROM ops.search_faults(%s, 5, p_rerank => NULL)", (QUERY,)) == BAD_ARG


def test_propose_agent_cannot_search(db):
    assert search(db, "agent_propose", QUERY, k=5, rerank=True, component="ZZ") == DENIED


def test_grants(db):
    q = f"SELECT has_function_privilege(%s, '{SIG}', 'EXECUTE')"
    assert one(db, q, ("api_writer",))[0] and one(db, q, ("agent_read",))[0]
    assert not one(db, q, ("agent_propose",))[0]
    assert not one(db, f"SELECT bool_or(a.grantee = 0) FROM pg_proc p, aclexplode(p.proacl) a "
                       f"WHERE p.oid = '{SIG}'::regprocedure")[0]


def test_one_overload(db):
    """0018 and 0020 dropped the older signatures: one search_faults, ending in rerank_status."""
    rows = db.execute("SELECT pg_get_function_identity_arguments(oid), pg_get_function_result(oid) FROM pg_proc "
                      "WHERE proname = 'search_faults' AND pronamespace = 'ops'::regnamespace").fetchall()
    assert len(rows) == 1 and rows[0][1].endswith("rerank_status text)"), rows
