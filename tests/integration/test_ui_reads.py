"""The web UI's typed reads (db/migrations/0016, 0017): the API can call them, no agent can, none of them writes,
and what they return agrees with the tables they read."""
import pytest

from dbhelpers import DENIED, as_role, one

UI_READS = [
    "SELECT * FROM ops.list_vessels()",
    "SELECT * FROM ops.fault_detail(1)",
    "SELECT * FROM ops.recent_faults(5)",
    "SELECT * FROM ops.desk_stats()",
    "SELECT * FROM ops.component_graph('BT')",
    "SELECT * FROM ops.proposal_detail(1)",
]


@pytest.mark.parametrize("sql", UI_READS)
def test_api_may_call(db, sql):
    assert as_role(db, "api_writer", sql) != DENIED


@pytest.mark.parametrize("role", ["agent_read", "agent_propose"])
@pytest.mark.parametrize("sql", UI_READS)
def test_agents_may_not_call(db, role, sql):
    assert as_role(db, role, sql) == DENIED


def test_public_has_no_execute(db):
    rows = db.execute("""SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                          WHERE n.nspname = 'ops' AND p.proname = ANY(%s)
                            AND has_function_privilege('public', p.oid, 'EXECUTE')""",
                      (["list_vessels", "fault_detail", "recent_faults", "desk_stats", "component_graph",
                        "proposal_detail"],)).fetchall()
    assert rows == []


def test_none_of_them_writes(db):
    vol = db.execute("""SELECT p.proname, p.provolatile, p.prosecdef FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                         WHERE n.nspname = 'ops' AND p.proname = ANY(%s)""",
                     (["list_vessels", "fault_detail", "recent_faults", "desk_stats", "component_graph",
                       "proposal_detail"],)).fetchall()
    assert len(vol) == 6
    assert all(v == "s" and not secdef for _, v, secdef in vol)   # STABLE and SECURITY INVOKER


def test_fault_detail_matches_sink(db):
    fid = one(db, "SELECT min(id) FROM ops.fault_search WHERE component_code IS NOT NULL")[0]
    r = as_role(db, "api_writer", "SELECT id, component_code, error_code, embedded, dims FROM ops.fault_detail(%s)", (fid,))
    s = one(db, "SELECT id, component_code, error_code, embedding IS NOT NULL, vector_dims(embedding) FROM ops.fault_search WHERE id = %s", (fid,))
    assert r == [tuple(s)]


def test_fault_detail_rejects_bad_id(db):
    assert as_role(db, "api_writer", "SELECT * FROM ops.fault_detail(0)") == "22023"
    assert as_role(db, "api_writer", "SELECT * FROM ops.recent_faults(0)") == "22023"
    assert as_role(db, "api_writer", "SELECT * FROM ops.recent_faults(5, 'x')") == "22023"
    assert as_role(db, "api_writer", "SELECT * FROM ops.component_graph('bad code')") == "22023"


def test_component_graph_matches_relational(db):
    """The Cypher traversal agrees with the relational tables the graph was loaded from."""
    direct = {r[0] for r in db.execute("SELECT part_no FROM ops.component_parts WHERE component_code = 'BT'").fetchall()}
    subs = {(r[0], r[1]) for r in db.execute(
        """SELECT s.substitute_part_no, s.part_no FROM ops.part_substitutes s
            JOIN ops.component_parts cp ON cp.part_no = s.part_no AND cp.component_code = 'BT'""").fetchall()}
    rows = as_role(db, "api_writer", "SELECT part_no, substitute_for FROM ops.component_graph('BT')")
    assert {p for p, f in rows if f is None} == direct
    assert {(p, f) for p, f in rows if f is not None} == subs


def test_desk_stats_counts(db):
    s = as_role(db, "api_writer", "SELECT reports, vectors, live_reports FROM ops.desk_stats()")[0]
    assert s == tuple(one(db, "SELECT count(*), count(embedding), count(*) FILTER (WHERE source = 'api') FROM ops.fault_search"))
