-- The in-database pipeline: fault_reports -> extract (gpt-5.4, managed) -> embed (text-embedding-3-small, 1536)
-- -> fault_search. Runs as pipeline_owner (non-superuser; ai.run() rejects superusers). Applied AFTER the
-- reference data is loaded: the extraction prompt lists the canonical component names from ops.components, so
-- the prompt and the taxonomy can't drift. Idempotent: skipped if the pipeline exists (visible to its owner only).
-- No chunk_step (fault reports are short). Sink pre-created with PK + on_conflict. Transcripts are data: they
-- reach the model only as the step input, never as part of these instructions (non-negotiable 5).
SET LOCAL ROLE pipeline_owner;

DO $$
DECLARE
  v_components text;
BEGIN
  IF EXISTS (SELECT 1 FROM ai.list_pipelines() WHERE name = 'fault_pipeline') THEN
    RETURN;
  END IF;
  SELECT string_agg(name, ', ' ORDER BY name) INTO v_components FROM ops.components;
  IF v_components IS NULL THEN
    RAISE EXCEPTION 'ops.components is empty: load reference data before creating the pipeline';
  END IF;

  PERFORM ai.create_pipeline(
    name    => 'fault_pipeline',
    source  => ai.table_source(table_name => 'fault_reports', incremental_column => 'updated_at', schema_name => 'ops'),
    steps   => ARRAY[
      ai.extract_step(
        input => 'transcript',
        data  => ARRAY[
          format('component: string - the faulty ship component; answer with exactly one of: %s; or other', v_components),
          'symptom: string - the observed symptom in a few words',
          'error_code: string - alarm or fault code quoted in the report exactly as written, empty if none',
          'part_numbers: string - comma-separated part numbers quoted in the report, empty if none'],
        model => 'default-chat'),
      ai.embed_step(input => 'transcript', model => 'default-embedding', dimensions => 1536)
    ],
    sink    => ai.table_sink(
      table_name         => 'fault_search',
      schema_name        => 'ops',
      on_conflict        => ARRAY['id'],
      on_conflict_action => 'DO UPDATE SET vessel_code = EXCLUDED.vessel_code, vessel_class = EXCLUDED.vessel_class, '
                            'engine_model = EXCLUDED.engine_model, severity = EXCLUDED.severity, '
                            'reported_at = EXCLUDED.reported_at, transcript = EXCLUDED.transcript, '
                            'source = EXCLUDED.source, updated_at = EXCLUDED.updated_at, '
                            'metadata = EXCLUDED.metadata, embedding = EXCLUDED.embedding, indexed_at = clock_timestamp()'),
    trigger => 'on_change'
  );
END $$;

-- Catch-up: runs started while another is active don't queue (CHALLENGE C6, spike 3 burst test).
-- Created INACTIVE: active, it would fire within a minute and start the initial backfill on its own, racing the
-- explicit, capped run in data/load.py run-pipeline (which activates it once the sink is complete). Created only if
-- missing, so a re-run never re-activates a job someone paused.
DO $$
DECLARE jid bigint;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM cron.job WHERE jobname = 'fault-pipeline-catchup') THEN
    jid := cron.schedule('fault-pipeline-catchup', '* * * * *', $cmd$SELECT ai.run('fault_pipeline')$cmd$);
    PERFORM cron.alter_job(jid, active := false);
  END IF;
END $$;
