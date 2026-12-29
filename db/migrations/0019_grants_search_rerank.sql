-- Grants for the reranking search_faults (0018): the same callers as 0013, the API and the read agent. agent_propose
-- still can't search fault reports (ADR 0005, milestone 4 approval). Reviewed like code.
SET LOCAL ROLE ops_owner;
REVOKE ALL ON FUNCTION ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer, boolean, integer)
  FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer, boolean, integer)
  TO api_writer, agent_read;
RESET ROLE;
