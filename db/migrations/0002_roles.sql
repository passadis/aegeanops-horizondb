-- Group roles. No passwords anywhere: logins are Entra principals mapped by a hook (ADR 0002, ADR 0004).
--   ops_owner      NOLOGIN  owns reference + workflow tables and their functions
--   pipeline_owner LOGIN    owns the pipeline source/sink and the intake function; LOGIN because pg_durable runs
--                           the graph as this role; member of azure_pg_admin because df.start requires it (ADR 0003)
--   api_writer     NOLOGIN  the API: typed intake + reads
--   agent_read     NOLOGIN  agents A (search, graph): reads only
--   agent_propose  NOLOGIN  agent B: EXECUTE ops.propose_repair() only (ADR 0005)
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['ops_owner', 'pipeline_owner', 'api_writer', 'agent_read', 'agent_propose'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE', r);
    END IF;
  END LOOP;
END $$;

ALTER ROLE pipeline_owner LOGIN PASSWORD NULL;
GRANT azure_pg_admin TO pipeline_owner;

-- The migration principal (Entra admin) must be able to SET ROLE to the owners.
GRANT ops_owner, pipeline_owner TO CURRENT_USER;
