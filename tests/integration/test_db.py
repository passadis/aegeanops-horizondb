"""Live checks against HorizonDB after: migrate migrations -> load seed -> migrate pipelines -> run-pipeline -> post_seed.

Set AEGEANOPS_PGHOST (read-write FQDN) and AEGEANOPS_PGUSER (Entra admin). Skipped otherwise.
Role checks use SET ROLE with membership granted WITH INHERIT FALSE, so the admin gains no privileges by it.
"""
import os

import pytest

import aegean_seed
import migrate
from dbhelpers import DENIED, LIVE, as_role, one

pytestmark = pytest.mark.skipif(not LIVE, reason="needs AEGEANOPS_PGHOST and AEGEANOPS_PGUSER")


def test_migrations_rerun_cleanly(db):
    for stage in ("migrations", "pipelines", "post_seed"):
        results = migrate.apply(db, stage, force=True)
        assert results and all(state == "applied" for _, state, _ in results)


def test_sink_complete(db):
    src, sink, emb, meta = one(db, """SELECT (SELECT count(*) FROM ops.fault_reports), count(*), count(embedding),
                                             count(metadata) FROM ops.fault_search""")
    assert src >= aegean_seed.N_REPORTS
    assert sink == emb == meta == src  # count(col), not count(*): a silent drop shows here


def test_filter_columns_copied(db):
    n, vc, em, sev, rep, vcode = one(db, """SELECT count(*), count(vessel_class), count(engine_model), count(severity),
                                                   count(reported_at), count(vessel_code) FROM ops.fault_search""")
    assert n == vc == em == sev == rep == vcode
    mismatch = one(db, """SELECT count(*) FROM ops.fault_reports r JOIN ops.fault_search s USING (id)
                           WHERE (r.severity, r.vessel_class, r.engine_model) IS DISTINCT FROM
                                 (s.severity, s.vessel_class, s.engine_model)""")[0]
    assert mismatch == 0  # severity comes from the source row, never from extraction


def test_embedding_dimensions(db):
    assert one(db, "SELECT DISTINCT vector_dims(embedding) FROM ops.fault_search")[0] == 1536


def test_metadata_keys_exact(db):
    keys = {r[0] for r in db.execute("SELECT DISTINCT jsonb_object_keys(metadata) FROM ops.fault_search").fetchall()}
    assert keys == {"component", "symptom", "error_code", "part_numbers"}


def test_extraction_accuracy_floor(db):
    """Regression guard; the measured values are in BLOG_NOTES. Floors set from the first measured run."""
    comp, code = one(db, """SELECT avg((s.component_code = t.component_code)::int),
                                   avg((coalesce(s.error_code, '') = t.error_code)::int)
                              FROM eval.fault_truth t JOIN ops.fault_search s ON s.id = t.fault_id""")
    assert comp is not None and float(comp) >= float(os.environ.get("AEGEANOPS_MIN_COMPONENT_ACC", "0.90"))
    assert float(code) >= float(os.environ.get("AEGEANOPS_MIN_CODE_ACC", "0.95"))


def test_reference_data_and_fixtures(db):
    s = aegean_seed.generate()
    assert one(db, "SELECT count(*) FROM ops.parts")[0] == len(s.parts)
    stock = dict(db.execute("SELECT part_no, sum(qty_on_hand) FROM ops.inventory GROUP BY 1").fetchall())
    assert stock["HP-4471"] == 0 and stock["HP-4479"] == 3 and stock["BR-6620"] == 1
    assert one(db, "SELECT digest FROM eval.seed_runs")[0] == s.digest()


def test_graph_matches_relational(db):
    db.execute('SET search_path = ag_catalog, "$user", public')
    try:
        def cy(q):
            return int(str(one(db, f"SELECT * FROM cypher('parts_graph', $q$ {q} $q$) AS (n agtype)")[0]))
        assert cy("MATCH (p:Part) RETURN count(p)") == one(db, "SELECT count(*) FROM ops.parts")[0]
        assert cy("MATCH (:Component)-[e:USES]->(:Part) RETURN count(e)") == one(db, "SELECT count(*) FROM ops.component_parts")[0]
        assert cy("MATCH (:Part)-[e:SUBSTITUTED_BY]->(:Part) RETURN count(e)") == one(db, "SELECT count(*) FROM ops.part_substitutes")[0]
        assert cy("MATCH (:Part)-[e:SUPPLIED_BY]->(:Supplier) RETURN count(e)") == one(db, "SELECT count(*) FROM ops.parts")[0]
        sub = one(db, """SELECT * FROM cypher('parts_graph', $q$ MATCH (:Part {part_no: 'HP-4471'})-[:SUBSTITUTED_BY]->(s:Part)
                                                  RETURN s.part_no $q$) AS (p agtype)""")[0]
        assert str(sub).strip('"') == "HP-4479"
    finally:
        db.execute("RESET search_path")


def test_agent_read_grants(db):
    assert isinstance(as_role(db, "agent_read", "SELECT count(*) FROM ops.fault_search"), list)
    assert isinstance(as_role(db, "agent_read", "SELECT count(*) FROM ops.inventory"), list)
    assert as_role(db, "agent_read", "SELECT count(*) FROM ops.fault_reports") == DENIED
    assert as_role(db, "agent_read", "SELECT count(*) FROM eval.fault_truth") == DENIED
    assert as_role(db, "agent_read", "UPDATE ops.inventory SET qty_on_hand = 0") == DENIED
    assert as_role(db, "agent_read", "SELECT ops.propose_repair(1, 'HP-4479', 1, 'x')") == DENIED
    assert as_role(db, "agent_read", "SELECT ops.submit_fault_report('AV-01', 'low', 'agent should not file reports')") == DENIED


def test_agent_propose_grants(db):
    fid = one(db, "SELECT min(id) FROM ops.fault_reports")[0]
    rows = as_role(db, "agent_propose", "SELECT ops.propose_repair(%s, 'HP-4479', 1, 'test proposal')", (fid,))
    assert isinstance(rows, list) and rows[0][0] > 0  # rolled back afterwards
    # Reads parts/stock (milestone 4, for proposing parts that exist), but never writes them or sees faults.
    assert isinstance(as_role(db, "agent_propose", "SELECT count(*) FROM ops.inventory"), list)
    assert as_role(db, "agent_propose", "UPDATE ops.inventory SET qty_reserved = 0") == DENIED
    assert as_role(db, "agent_propose", "SELECT count(*) FROM ops.fault_reports") == DENIED
    assert as_role(db, "agent_propose", "SELECT count(*) FROM ops.fault_search") == DENIED
    assert as_role(db, "agent_propose", "INSERT INTO ops.reservations (proposal_id, part_no, depot, qty) VALUES (1, 'HP-4479', 'Depot North', 1)") == DENIED
    assert as_role(db, "agent_propose", "INSERT INTO ops.work_orders (proposal_id, fault_id, vessel_code, opened_by) VALUES (1, 1, 'AV-01', 'x')") == DENIED
    assert as_role(db, "agent_propose", "INSERT INTO ops.approvals (proposal_id, decision, approved_by) VALUES (1, 'approve', 'x')") == DENIED


def test_api_writer_grants(db):
    assert as_role(db, "api_writer", "INSERT INTO ops.fault_reports (vessel_code, vessel_class, engine_model, severity, transcript) "
                                     "VALUES ('AV-01', 'x', 'x', 'low', 'direct insert must fail')") == DENIED
    assert as_role(db, "api_writer", "UPDATE ops.inventory SET qty_on_hand = 0") == DENIED
    assert as_role(db, "api_writer", "SELECT ops.propose_repair(1, 'HP-4479', 1, 'x')") == DENIED


def test_intake_rejects_unknown_vessel(db):
    assert as_role(db, "api_writer", "SELECT ops.submit_fault_report('ZZ-99', 'low', 'no such vessel exists here')") == "23503"


def test_indexes_present(db):
    idx = {r[0]: r[1] for r in db.execute("""SELECT indexname, indexdef FROM pg_indexes
                                              WHERE schemaname = 'ops' AND tablename = 'fault_search'""").fetchall()}
    assert "USING diskann" in idx["fault_search_embedding_diskann"]
    assert "USING bm25" in idx["fault_search_transcript_bm25"]


def test_catchup_job_scheduled(db):
    # cron.job has row-level security: only the job's owner sees it (spike 3).
    rows = as_role(db, "pipeline_owner", "SELECT username, schedule FROM cron.job WHERE jobname = 'fault-pipeline-catchup'")
    assert rows == [("pipeline_owner", "* * * * *")]
