-- Typed read functions: the only search and parts queries agents call (CLAUDE.md non-negotiable 4: no free-form SQL
-- from a model). SECURITY INVOKER, so the caller's own grants still decide what it can read (agent_read, api_writer);
-- every argument is validated here, whatever the API or agent already checked.
-- Hybrid search follows "Hybrid search in Azure HorizonDB", section "Combine hybrid search with metadata filters"
-- (learn.microsoft.com/azure/horizondb/ai/hybrid-search): BM25 + DiskANN, filters inside each candidate set, RRF k=60.
-- ai.search() isn't used because it filters only after retrieval.
-- A third RRF ranker matches code-like tokens typed in the query (e.g. STG-417) exactly against the extracted
-- error_code column. Measured 2026-12-28 with two-way RRF only: for 'steering feels off STG-417', report 606 (one of the
-- 4 carrying the code) was BM25 rank 4 but vector rank 17, so RRF put it 7th, below semantic near-misses with another
-- code (BLOG_NOTES). Learn: RRF "composes naturally with more than two rankers (for example, graph search and
-- structured filters)". DROP + CREATE because the OUT columns changed (code_rank); 0013 restates the grants.
SET LOCAL ROLE ops_owner;

DROP FUNCTION IF EXISTS ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer);

CREATE OR REPLACE FUNCTION ops.search_faults(
  p_query          text,
  p_k              integer     DEFAULT 10,
  p_vessel_class   text        DEFAULT NULL,
  p_engine_model   text        DEFAULT NULL,
  p_severity       text[]      DEFAULT NULL,
  p_since          timestamptz DEFAULT NULL,
  p_component_code text        DEFAULT NULL,
  p_query_vec      vector(1536) DEFAULT NULL,   -- reuse a query embedding (benchmarks); NULL = embed p_query here
  p_pool           integer     DEFAULT 50)      -- candidates per ranker before fusion
RETURNS TABLE (
  id bigint, rrf_score numeric, bm25_rank bigint, vec_rank bigint, code_rank bigint,
  vessel_code text, vessel_class text, engine_model text, severity text, reported_at timestamptz,
  component_code text, error_code text, transcript text)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $fn$
#variable_conflict use_column
DECLARE
  v_vec   vector(1536);
  v_codes text[];
BEGIN
  IF p_query IS NULL OR length(btrim(p_query)) NOT BETWEEN 1 AND 500 THEN
    RAISE EXCEPTION 'p_query must be 1-500 characters' USING ERRCODE = '22023';
  END IF;
  IF p_k IS NULL OR p_k NOT BETWEEN 1 AND 50 THEN
    RAISE EXCEPTION 'p_k must be between 1 and 50' USING ERRCODE = '22023';
  END IF;
  IF p_pool IS NULL OR p_pool NOT BETWEEN p_k AND 200 THEN
    RAISE EXCEPTION 'p_pool must be between p_k and 200' USING ERRCODE = '22023';
  END IF;
  IF p_severity IS NOT NULL AND NOT p_severity <@ ARRAY['low', 'medium', 'high', 'critical'] THEN
    RAISE EXCEPTION 'p_severity values must be low, medium, high or critical' USING ERRCODE = '22023';
  END IF;
  IF p_component_code IS NOT NULL AND p_component_code !~ '^[A-Z0-9-]{2,20}$' THEN
    RAISE EXCEPTION 'p_component_code is not a valid code' USING ERRCODE = '22023';
  END IF;

  -- Code-like tokens: letters/digits joined by hyphens, 2-20 characters, at most 5. Only used as equality values.
  SELECT coalesce(array_agg(DISTINCT m[1]) FILTER (WHERE length(m[1]) BETWEEN 2 AND 20), '{}')
    INTO v_codes
    FROM regexp_matches(upper(p_query), '[A-Z0-9]+(?:-[A-Z0-9]+)+', 'g') AS m;
  v_codes := v_codes[1:5];

  v_vec := coalesce(p_query_vec,
                    ai.embed(text => p_query, model => 'default-embedding', dimensions => 1536)::vector(1536));

  RETURN QUERY
  WITH bm25 AS (
    SELECT s.id, row_number() OVER (ORDER BY s.transcript <@> to_bm25query(p_query, 'ops.fault_search_transcript_bm25')) AS r
      FROM ops.fault_search s
     WHERE (p_vessel_class   IS NULL OR s.vessel_class   = p_vessel_class)
       AND (p_engine_model   IS NULL OR s.engine_model   = p_engine_model)
       AND (p_severity       IS NULL OR s.severity       = ANY (p_severity))
       AND (p_since          IS NULL OR s.reported_at   >= p_since)
       AND (p_component_code IS NULL OR s.component_code = p_component_code)
     ORDER BY s.transcript <@> to_bm25query(p_query, 'ops.fault_search_transcript_bm25')
     LIMIT p_pool
  ), vec AS (
    SELECT s.id, row_number() OVER (ORDER BY s.embedding <=> v_vec) AS r
      FROM ops.fault_search s
     WHERE s.embedding IS NOT NULL
       AND (p_vessel_class   IS NULL OR s.vessel_class   = p_vessel_class)
       AND (p_engine_model   IS NULL OR s.engine_model   = p_engine_model)
       AND (p_severity       IS NULL OR s.severity       = ANY (p_severity))
       AND (p_since          IS NULL OR s.reported_at   >= p_since)
       AND (p_component_code IS NULL OR s.component_code = p_component_code)
     ORDER BY s.embedding <=> v_vec
     LIMIT p_pool
  ), code AS (
    SELECT s.id, row_number() OVER (ORDER BY s.reported_at DESC, s.id) AS r
      FROM ops.fault_search s
     WHERE cardinality(v_codes) > 0
       AND s.error_code = ANY (v_codes)
       AND (p_vessel_class   IS NULL OR s.vessel_class   = p_vessel_class)
       AND (p_engine_model   IS NULL OR s.engine_model   = p_engine_model)
       AND (p_severity       IS NULL OR s.severity       = ANY (p_severity))
       AND (p_since          IS NULL OR s.reported_at   >= p_since)
       AND (p_component_code IS NULL OR s.component_code = p_component_code)
     ORDER BY s.reported_at DESC, s.id
     LIMIT p_pool
  )
  SELECT s.id,
         round((1.0 / (60 + coalesce(b.r, 1000)) + 1.0 / (60 + coalesce(v.r, 1000))
                + CASE WHEN x.r IS NULL THEN 0 ELSE 1.0 / (60 + x.r) END)::numeric, 6),
         b.r, v.r, x.r,
         s.vessel_code, s.vessel_class, s.engine_model, s.severity, s.reported_at,
         s.component_code, s.error_code, s.transcript
    FROM ops.fault_search s
    LEFT JOIN bm25 b ON b.id = s.id
    LEFT JOIN vec  v ON v.id = s.id
    LEFT JOIN code x ON x.id = s.id
   WHERE b.id IS NOT NULL OR v.id IS NOT NULL OR x.id IS NOT NULL
   ORDER BY 2 DESC, s.id
   LIMIT p_k;
END
$fn$;

-- Exact code lookup: the extracted, upper-cased error_code column (btree), no model call.
CREATE OR REPLACE FUNCTION ops.faults_by_error_code(p_code text, p_limit integer DEFAULT 20)
RETURNS TABLE (id bigint, vessel_code text, severity text, reported_at timestamptz, component_code text, error_code text, transcript text)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_code IS NULL OR upper(btrim(p_code)) !~ '^[A-Z0-9-]{2,20}$' THEN
    RAISE EXCEPTION 'p_code is not a valid code' USING ERRCODE = '22023';
  END IF;
  IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 THEN
    RAISE EXCEPTION 'p_limit must be between 1 and 100' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY
  SELECT s.id, s.vessel_code, s.severity, s.reported_at, s.component_code, s.error_code, s.transcript
    FROM ops.fault_search s
   WHERE s.error_code = upper(btrim(p_code))
   ORDER BY s.reported_at DESC, s.id
   LIMIT p_limit;
END
$fn$;

-- Stock per depot for one part.
CREATE OR REPLACE FUNCTION ops.part_availability(p_part_no text)
RETURNS TABLE (part_no text, depot text, qty_on_hand integer, qty_reserved integer, qty_available integer)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_part_no IS NULL OR p_part_no !~ '^[A-Z0-9-]{2,20}$' THEN
    RAISE EXCEPTION 'p_part_no is not a valid part number' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY
  SELECT i.part_no, i.depot, i.qty_on_hand, i.qty_reserved, i.qty_on_hand - i.qty_reserved
    FROM ops.inventory i
   WHERE i.part_no = p_part_no
   ORDER BY i.depot;
END
$fn$;

-- A part and its substitutes (AGE: SUBSTITUTED_BY, one hop), with supplier and stock per depot.
-- The Cypher parameter map is bound with EXECUTE ... USING: AGE requires a parameter, not a literal.
CREATE OR REPLACE FUNCTION ops.part_options(p_part_no text)
RETURNS TABLE (part_no text, relation text, supplier_code text, lead_time_days integer, depot text, qty_available integer)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = ag_catalog, pg_catalog, public
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_part_no IS NULL OR p_part_no !~ '^[A-Z0-9-]{2,20}$' THEN
    RAISE EXCEPTION 'p_part_no is not a valid part number' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY EXECUTE $q$
    WITH g AS (
      SELECT btrim(x.part_no::text, '"') AS part_no, btrim(x.relation::text, '"') AS relation
        FROM cypher('parts_graph', $c$
               MATCH (p:Part {part_no: $part_no})
               OPTIONAL MATCH (p)-[:SUBSTITUTED_BY]->(s:Part)
               WITH p, collect(s.part_no) AS subs
               UNWIND ([p.part_no] + subs) AS pn
               RETURN pn, CASE WHEN pn = p.part_no THEN 'requested' ELSE 'substitute' END
             $c$, $1) AS x(part_no agtype, relation agtype)
    )
    SELECT g.part_no, g.relation, p.supplier_code, sup.lead_time_days, i.depot, i.qty_on_hand - i.qty_reserved
      FROM g
      JOIN ops.parts p       ON p.part_no = g.part_no
      JOIN ops.suppliers sup ON sup.supplier_code = p.supplier_code
      LEFT JOIN ops.inventory i ON i.part_no = g.part_no
     ORDER BY g.relation, g.part_no, i.depot
  $q$ USING (jsonb_build_object('part_no', p_part_no)::text)::agtype;
END
$fn$;

-- Parts a component uses (AGE: USES, then SUPPLIED_BY), with total availability.
CREATE OR REPLACE FUNCTION ops.component_parts_graph(p_component_code text)
RETURNS TABLE (part_no text, description text, supplier_code text, lead_time_days integer, qty_available bigint)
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
      SELECT btrim(x.part_no::text, '"') AS part_no, btrim(x.supplier::text, '"') AS supplier_code
        FROM cypher('parts_graph', $c$
               MATCH (:Component {code: $code})-[:USES]->(p:Part)-[:SUPPLIED_BY]->(s:Supplier)
               RETURN p.part_no, s.code
             $c$, $1) AS x(part_no agtype, supplier agtype)
    )
    SELECT g.part_no, p.description, g.supplier_code, sup.lead_time_days,
           coalesce((SELECT sum(i.qty_on_hand - i.qty_reserved) FROM ops.inventory i WHERE i.part_no = g.part_no), 0)
      FROM g
      JOIN ops.parts p       ON p.part_no = g.part_no
      JOIN ops.suppliers sup ON sup.supplier_code = g.supplier_code
     ORDER BY g.part_no
  $q$ USING (jsonb_build_object('code', p_component_code)::text)::agtype;
END
$fn$;
