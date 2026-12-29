-- Grants for search_faults with rerank_status (0020): unchanged callers, the API and the read agent. agent_propose
-- still can't search fault reports (ADR 0005). Reviewed like code.
SET LOCAL ROLE ops_owner;
REVOKE ALL ON FUNCTION ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer, boolean, integer)
  FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer, boolean, integer)
  TO api_writer, agent_read;
RESET ROLE;
