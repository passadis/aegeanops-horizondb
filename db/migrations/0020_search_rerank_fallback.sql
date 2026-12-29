-- search_faults survives a throttled reranker (0018 + rerank_status). Measured 2026-12-28 (BLOG_NOTES): the managed
-- default-reranker answers 429 "RateLimitReached ... Retry after N seconds" after about one call, and Learn states no
-- rate limit for AI Model Management models. A search must not fail because its optional fourth stage is throttled:
-- when ai.rank raises SQLSTATE 58000 (system_error, what the 429 surfaces as) the function returns the fused RRF order
-- and says so in rerank_status. Any other error still raises. Values: 'off' (not asked), 'reranked',
-- 'unavailable: <model error>' (fused order returned). Fused retrieval, filters and validation are unchanged from 0018.
-- DROP + CREATE because the OUT columns change; 0021 restates the grants.
SET LOCAL ROLE ops_owner;

DROP FUNCTION IF EXISTS ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer, boolean, integer);

CREATE OR REPLACE FUNCTION ops.search_faults(
  p_query          text,
  p_k              integer     DEFAULT 10,
  p_vessel_class   text        DEFAULT NULL,
  p_engine_model   text        DEFAULT NULL,
  p_severity       text[]      DEFAULT NULL,
  p_since          timestamptz DEFAULT NULL,
  p_component_code text        DEFAULT NULL,
  p_query_vec      vector(1536) DEFAULT NULL,   -- reuse a query embedding (benchmarks); NULL = embed p_query here
  p_pool           integer     DEFAULT 50,      -- candidates per ranker before fusion
  p_rerank         boolean     DEFAULT false,   -- rerank the fused shortlist with default-reranker
  p_rerank_pool    integer     DEFAULT 30)      -- fused candidates sent to the reranker
RETURNS TABLE (
  id bigint, rrf_score numeric, bm25_rank bigint, vec_rank bigint, code_rank bigint,
  vessel_code text, vessel_class text, engine_model text, severity text, reported_at timestamptz,
  component_code text, error_code text, transcript text,
  fused_rank bigint, rerank_rank bigint, rerank_score double precision, rerank_status text)
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $fn$
#variable_conflict use_column
DECLARE
  v_vec   vector(1536);
  v_codes text[];
  v_short integer;
  v_ids   bigint[];
  v_docs  text[];
  v_status text;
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
  IF p_rerank IS NULL OR p_rerank_pool IS NULL OR p_rerank_pool NOT BETWEEN p_k AND 50 THEN
    RAISE EXCEPTION 'p_rerank_pool must be between p_k and 50' USING ERRCODE = '22023';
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

  -- Fused shortlist: p_k hits without reranking (exactly the 0012 result), p_rerank_pool hits with it.
  v_short := CASE WHEN p_rerank THEN p_rerank_pool ELSE p_k END;

  CREATE TEMP TABLE IF NOT EXISTS pg_temp.search_fused (
    id bigint, rrf_score numeric, bm25_rank bigint, vec_rank bigint, code_rank bigint, vessel_code text,
    vessel_class text, engine_model text, severity text, reported_at timestamptz, component_code text,
    error_code text, transcript text, fused_rank bigint) ON COMMIT DROP;
  TRUNCATE pg_temp.search_fused;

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
  ), fused AS (
    SELECT s.id,
           round((1.0 / (60 + coalesce(b.r, 1000)) + 1.0 / (60 + coalesce(v.r, 1000))
                  + CASE WHEN x.r IS NULL THEN 0 ELSE 1.0 / (60 + x.r) END)::numeric, 6) AS rrf,
           b.r AS br, v.r AS vr, x.r AS xr,
           s.vessel_code, s.vessel_class, s.engine_model, s.severity, s.reported_at,
           s.component_code, s.error_code, s.transcript
      FROM ops.fault_search s
      LEFT JOIN bm25 b ON b.id = s.id
      LEFT JOIN vec  v ON v.id = s.id
      LEFT JOIN code x ON x.id = s.id
     WHERE b.id IS NOT NULL OR v.id IS NOT NULL OR x.id IS NOT NULL
  )
  INSERT INTO pg_temp.search_fused
  SELECT f.id, f.rrf, f.br, f.vr, f.xr, f.vessel_code, f.vessel_class, f.engine_model, f.severity, f.reported_at,
         f.component_code, f.error_code, f.transcript, row_number() OVER (ORDER BY f.rrf DESC, f.id)
    FROM fused f
   ORDER BY f.rrf DESC, f.id
   LIMIT v_short;

  IF NOT p_rerank THEN
    RETURN QUERY
    SELECT f.id, f.rrf_score, f.bm25_rank, f.vec_rank, f.code_rank, f.vessel_code, f.vessel_class, f.engine_model,
           f.severity, f.reported_at, f.component_code, f.error_code, f.transcript, f.fused_rank,
           NULL::bigint, NULL::double precision, 'off'::text
      FROM pg_temp.search_fused f ORDER BY f.fused_rank;
    RETURN;
  END IF;

  SELECT array_agg(f.id ORDER BY f.fused_rank), array_agg(f.transcript ORDER BY f.fused_rank)
    INTO v_ids, v_docs FROM pg_temp.search_fused f;
  IF v_ids IS NULL THEN
    RETURN;                                   -- nothing retrieved: no reranker call
  END IF;

  -- The model call is materialised inside its own block, so a throttled call leaves nothing half-returned.
  CREATE TEMP TABLE IF NOT EXISTS pg_temp.search_ranked (id bigint, rank bigint, score double precision) ON COMMIT DROP;
  TRUNCATE pg_temp.search_ranked;
  BEGIN
    INSERT INTO pg_temp.search_ranked
    SELECT r.id, r.rank, r.score
      FROM ai.rank(query => p_query, data => v_docs, ids => v_ids, model => 'default-reranker') AS r;
  EXCEPTION WHEN SQLSTATE '58000' THEN
    v_status := 'unavailable: ' || left(SQLERRM, 200);
  END;

  IF v_status IS NOT NULL THEN
    RETURN QUERY
    SELECT f.id, f.rrf_score, f.bm25_rank, f.vec_rank, f.code_rank, f.vessel_code, f.vessel_class, f.engine_model,
           f.severity, f.reported_at, f.component_code, f.error_code, f.transcript, f.fused_rank,
           NULL::bigint, NULL::double precision, v_status
      FROM pg_temp.search_fused f ORDER BY f.fused_rank LIMIT p_k;
    RETURN;
  END IF;

  RETURN QUERY
  SELECT f.id, f.rrf_score, f.bm25_rank, f.vec_rank, f.code_rank, f.vessel_code, f.vessel_class, f.engine_model,
         f.severity, f.reported_at, f.component_code, f.error_code, f.transcript, f.fused_rank,
         r.rank, r.score, 'reranked'::text
    FROM pg_temp.search_ranked r
    JOIN pg_temp.search_fused f ON f.id = r.id
   ORDER BY r.rank
   LIMIT p_k;
END
$fn$;

-- Revoke in the same transaction that creates it (0014 lesson); 0021 grants.
REVOKE ALL ON FUNCTION ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer, boolean, integer)
  FROM PUBLIC;
RESET ROLE;
