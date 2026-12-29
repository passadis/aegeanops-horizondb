-- Typed reads for the web UI (milestone 4). Same rules as 0012: SECURITY INVOKER, so the caller's own grants decide
-- (api_writer already has SELECT on every table read here: 0009, 0011); every argument validated; search_path pinned.
-- Nothing here writes. Revoked from PUBLIC in this transaction; 0017 grants api_writer only.
SET LOCAL ROLE ops_owner;

-- Intake form: the vessels a report can be filed against.
CREATE OR REPLACE FUNCTION ops.list_vessels()
RETURNS TABLE (vessel_code text, name text, vessel_class text, engine_model text)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $fn$
  SELECT v.vessel_code, v.name, v.vessel_class, v.engine_model FROM ops.vessels v ORDER BY v.vessel_code;
$fn$;

-- One enriched report: what the in-database pipeline extracted, whether it holds a vector, and how long enrichment
-- took, measured in the database (indexed_at is set when the pipeline writes the sink row; reported_at at intake).
-- No row = not enriched yet (or no such report).
CREATE OR REPLACE FUNCTION ops.fault_detail(p_id bigint)
RETURNS TABLE (id bigint, vessel_code text, vessel_class text, engine_model text, severity text, reported_at timestamptz,
               transcript text, source text, component text, component_code text, component_name text, symptom text,
               error_code text, part_numbers text, embedded boolean, dims integer, indexed_at timestamptz,
               enrich_s numeric)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_id IS NULL OR p_id < 1 THEN
    RAISE EXCEPTION 'p_id must be a positive id' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY
  SELECT s.id, s.vessel_code, s.vessel_class, s.engine_model, s.severity, s.reported_at, s.transcript, s.source,
         s.component, s.component_code, c.name, nullif(btrim(s.metadata ->> 'symptom'), ''), s.error_code,
         nullif(btrim(s.metadata ->> 'part_numbers'), ''), s.embedding IS NOT NULL, vector_dims(s.embedding),
         s.indexed_at, round(extract(epoch FROM s.indexed_at - s.reported_at), 1)
    FROM ops.fault_search s
    LEFT JOIN ops.components c ON c.component_code = s.component_code
   WHERE s.id = p_id;
END
$fn$;

-- Newest enriched reports, optionally only live ('api') or seeded ones.
CREATE OR REPLACE FUNCTION ops.recent_faults(p_limit integer DEFAULT 20, p_source text DEFAULT NULL)
RETURNS TABLE (id bigint, vessel_code text, severity text, reported_at timestamptz, source text, component_code text,
               error_code text, excerpt text)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 THEN
    RAISE EXCEPTION 'p_limit must be between 1 and 100' USING ERRCODE = '22023';
  END IF;
  IF p_source IS NOT NULL AND p_source NOT IN ('api', 'seed') THEN
    RAISE EXCEPTION 'p_source must be api or seed' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY
  SELECT s.id, s.vessel_code, s.severity, s.reported_at, s.source, s.component_code, s.error_code, left(s.transcript, 160)
    FROM ops.fault_search s
   WHERE p_source IS NULL OR s.source = p_source
   ORDER BY s.reported_at DESC, s.id DESC
   LIMIT p_limit;
END
$fn$;

-- What one cluster holds, for the UI header: relational rows, vectors, graph edges, workflow state.
CREATE OR REPLACE FUNCTION ops.desk_stats()
RETURNS TABLE (reports bigint, vectors bigint, live_reports bigint, graph_nodes bigint, graph_edges bigint,
               pending_proposals bigint, work_orders bigint)
LANGUAGE plpgsql   -- not sql: a sql body is checked at CREATE as ops_owner, which has no USAGE on parts_graph
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $fn$
BEGIN
  RETURN QUERY
  SELECT (SELECT count(*) FROM ops.fault_search),
         (SELECT count(embedding) FROM ops.fault_search),
         (SELECT count(*) FROM ops.fault_search WHERE source = 'api'),
         (SELECT count(*) FROM parts_graph._ag_label_vertex),
         (SELECT count(*) FROM parts_graph._ag_label_edge),
         (SELECT count(*) FROM ops.repair_proposals WHERE status = 'pending'),
         (SELECT count(*) FROM ops.work_orders);
END
$fn$;

-- A component's parts and their substitutes in one Cypher traversal (AGE: USES, then SUBSTITUTED_BY one hop), with
-- supplier, lead time and total stock. substitute_for is NULL for a part the component uses directly.
CREATE OR REPLACE FUNCTION ops.component_graph(p_component_code text)
RETURNS TABLE (part_no text, substitute_for text, description text, supplier_code text, lead_time_days integer,
               qty_available bigint)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = ag_catalog, pg_catalog, public
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_component_code IS NULL OR p_component_code !~ '^[A-Z0-9-]{2,20}$' THEN
    RAISE EXCEPTION 'p_component_code is not a valid code' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH g AS (
      SELECT btrim(x.part_no::text, '"') AS part_no, nullif(btrim(x.sub::text, '"'), '') AS sub
        FROM cypher('parts_graph', $c$
               MATCH (:Component {code: $code})-[:USES]->(p:Part)
               OPTIONAL MATCH (p)-[:SUBSTITUTED_BY]->(s:Part)
               RETURN p.part_no, coalesce(s.part_no, '')
             $c$, $1) AS x(part_no agtype, sub agtype)
    ), n AS (
      SELECT DISTINCT g.part_no, NULL::text AS substitute_for FROM g
      UNION
      SELECT DISTINCT g.sub, g.part_no FROM g WHERE g.sub IS NOT NULL
    )
    SELECT n.part_no, n.substitute_for, p.description, p.supplier_code, sup.lead_time_days,
           coalesce((SELECT sum(i.qty_on_hand - i.qty_reserved) FROM ops.inventory i WHERE i.part_no = n.part_no), 0)
      FROM n
      JOIN ops.parts p       ON p.part_no = n.part_no
      JOIN ops.suppliers sup ON sup.supplier_code = p.supplier_code
     ORDER BY n.substitute_for NULLS FIRST, n.part_no
  $q$ USING (jsonb_build_object('code', p_component_code)::text)::agtype;
END
$fn$;

-- One proposal and everything that followed it: the decision, the reservation and the work order. The trail the UI
-- shows is read from the rows the commit wrote, not from the API's memory.
CREATE OR REPLACE FUNCTION ops.proposal_detail(p_id bigint)
RETURNS TABLE (id bigint, fault_id bigint, vessel_code text, part_no text, qty integer, note text, proposed_by text,
               proposed_at timestamptz, status text, decision text, decided_by text, decided_at timestamptz,
               reservation_id bigint, depot text, reserved_at timestamptz, work_order_id bigint,
               work_order_status text, opened_at timestamptz)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_id IS NULL OR p_id < 1 THEN
    RAISE EXCEPTION 'p_id must be a positive id' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY
  SELECT p.id, p.fault_id, f.vessel_code, p.part_no, p.qty, p.note, p.proposed_by, p.proposed_at, p.status,
         a.decision, a.approved_by, a.approved_at, r.id, r.depot, r.reserved_at, w.id, w.status, w.opened_at
    FROM ops.repair_proposals p
    LEFT JOIN ops.fault_search f ON f.id = p.fault_id
    LEFT JOIN ops.approvals a    ON a.proposal_id = p.id
    LEFT JOIN ops.reservations r ON r.proposal_id = p.id
    LEFT JOIN ops.work_orders w  ON w.proposal_id = p.id
   WHERE p.id = p_id;
END
$fn$;

-- Functions are EXECUTE-able by PUBLIC by default: revoke in the same transaction that creates them (0014 lesson).
REVOKE ALL ON FUNCTION ops.list_vessels(), ops.fault_detail(bigint), ops.recent_faults(integer, text), ops.desk_stats(),
                       ops.component_graph(text), ops.proposal_detail(bigint) FROM PUBLIC;
RESET ROLE;
